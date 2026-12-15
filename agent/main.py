"""The UnderCover Agent."""

import os
from typing import Annotated, Any, Literal, Self

import httpx
from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.agents.structured_output import ToolStrategy
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field, SecretStr, StringConstraints, model_validator

load_dotenv()

DEFAULT_MODEL = "gpt-6-luna"
OPENCODE_GO_BASE_URL = "https://opencode.ai/inference/go/openai/v1"
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Recommendation(BaseModel):
    """The decision backed by the policy wording and claim evidence."""

    outcome: Literal["approve", "decline", "refer"]
    amount_cents: Annotated[int, Field(strict=True, gt=0)] | None
    reason_sentences: Annotated[list[Text], Field(min_length=2, max_length=3)]
    policy_section: Text

    @model_validator(mode="after")
    def check_amount(self) -> Self:
        if (self.outcome == "approve") != (self.amount_cents is not None):
            raise ValueError("Provide a positive payout only for approvals.")
        return self

    def as_decision(self) -> dict[str, str | int]:
        decision: dict[str, str | int] = {
            "outcome": self.outcome,
            "explanation": " ".join(self.reason_sentences),
            "policy_section": self.policy_section,
        }
        if self.amount_cents is not None:
            decision["amount_cents"] = self.amount_cents
        return decision


def backend() -> httpx.Client:
    """Return a client for the UnderCover backend."""
    url = os.getenv("UNDERCOVER_API_URL", "http://127.0.0.1:8000")
    return httpx.Client(base_url=url, timeout=10)


def read_json(client: httpx.Client, path: str) -> Any:
    return client.get(path).raise_for_status().json()


def model(thread_id: str) -> ChatOpenAI:
    """Create the OpenCode Go client for one claim run."""
    name = os.getenv("MODEL_NAME")
    api_key = os.getenv("OPENCODE_API_KEY")
    if not api_key:
        raise ValueError(
            "Set OPENCODE_API_KEY in .env to a key with OpenCode Go access."
        )
    return ChatOpenAI(
        model=name or DEFAULT_MODEL,
        base_url=OPENCODE_GO_BASE_URL,
        api_key=SecretStr(api_key),
        default_headers={
            "User-Agent": "UnderCover-Agent/0.1.0",
            "x-opencode-session": thread_id,
        },
        use_responses_api=False,
        reasoning_effort=None if name else "low",
    )


def recommend(
    client: httpx.Client, claim_id: str, thread_id: str, llm: BaseChatModel
) -> Recommendation:
    path = f"/api/claims/{claim_id}"
    reads: set[str] = set()

    def record_read(step: str) -> None:
        client.post(
            f"{path}/activity", json={"thread_id": thread_id, "step": step}
        ).raise_for_status()
        reads.add(step)

    @tool
    def read_claim() -> dict[str, Any]:
        """Read this claim, its policy and plan, and the customer's claim history."""
        claim = read_json(client, path)
        record_read("claim_read")
        return claim

    @tool
    def read_policy_wording() -> str:
        """Read the contract that governs coverage and payouts."""
        wording = read_json(client, "/api/policy-wording")["text"]
        record_read("wording_read")
        return wording

    instructions = read_json(client, "/api/agent/instructions")["text"]
    agent = create_agent(
        llm,
        tools=[read_claim, read_policy_wording],
        system_prompt=instructions,
        response_format=ToolStrategy(Recommendation),
    )
    result = agent.invoke(
        {"messages": [{"role": "user", "content": f"Decide claim {claim_id}."}]},
        config={"configurable": {"thread_id": thread_id}, "recursion_limit": 30},
    )
    recommendation = result.get("structured_response")
    if reads != {"claim_read", "wording_read"} or not isinstance(
        recommendation, Recommendation
    ):
        raise ValueError("The agent did not read both sources and return a decision.")
    return recommendation


def run(claim_id: str, thread_id: str, llm: BaseChatModel | None = None) -> str:
    """Run the agent on one claim and return its recorded outcome."""
    path = f"/api/claims/{claim_id}"
    entry = {"thread_id": thread_id}
    with backend() as client:
        client.post(f"{path}/start", json=entry).raise_for_status()
        try:
            choice = recommend(client, claim_id, thread_id, llm or model(thread_id))
            state = (
                client.post(
                    f"{path}/decision", json={**entry, "decision": choice.as_decision()}
                )
                .raise_for_status()
                .json()
            )
            if choice.amount_cents is not None and state["status"] == "decided":
                client.post(
                    f"{path}/payment", json={"amount_cents": choice.amount_cents}
                ).raise_for_status()
        except (Exception, KeyboardInterrupt) as error:
            try:
                client.post(f"{path}/fail", json=entry).raise_for_status()
            except httpx.HTTPError as cleanup_error:
                error.add_note(
                    f"Could not update the claim after failure: {cleanup_error}"
                )
            raise
    label = {"approve": "Approved", "decline": "Declined", "refer": "Referred"}
    if state["status"] == "waiting_for_sign_off":
        return "Approved (waiting for sign-off)"
    return label[choice.outcome]
