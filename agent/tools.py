"""The claim agent's tools call the backend operations they are named after."""

import json
from dataclasses import dataclass
from typing import Annotated

from langchain.tools import ToolRuntime, tool

from agent import api
from agent.claim_work import ClaimWork


@dataclass
class ClaimContext:
    """The claim a claim agent is working on."""

    claim_id: str
    work: ClaimWork | None = None


@tool
def get_claim(runtime: ToolRuntime[ClaimContext]) -> str:
    """Get your claim in full: the story, the items claimed and the documents."""
    return json.dumps(api.get_claim(runtime.context.claim_id))


@tool
def get_policy(policy_id: str) -> str:
    """Get a policy: the plan, add-ons, purchase date, trip and travelers."""
    return json.dumps(api.get_policy(policy_id))


@tool
def get_claim_history(customer_id: str) -> str:
    """Get a customer's earlier claims, with the outcome and the amount paid."""
    return json.dumps(api.get_claim_history(customer_id))


@tool
def search_documents(query: str) -> str:
    """Find the sections of the wording and the manual containing one word or phrase."""
    return json.dumps(api.search_documents(query))


@tool(response_format="content_and_artifact")
def read_section(
    document: api.DocumentName, number: int
) -> tuple[str, tuple[api.StepKind, str]]:
    """Read one section of the policy wording or the claims manual in full."""
    section = api.read_section(document, number)
    read = f"{section['document_title']}, section {number}: {section['title']}"
    return json.dumps(section), ("reading", read)


@tool
def calculate_payout(
    policy_id: Annotated[str, "The customer's policy id"],
    benefit: api.Benefit,
    lines: list[api.PayoutLine],
    paid_by_others: Annotated[
        float, "Anything others have paid or refunded for the same loss, 0 if none"
    ],
) -> str:
    """Work out the payout on an approved claim with UnderCover's payout rules."""
    return json.dumps(api.calculate_payout(policy_id, benefit, lines, paid_by_others))


@tool
def record_decision(
    decision: api.DecisionKind,
    payout: Annotated[float, "In US dollars, and 0 for a decline or a referral"],
    section: Annotated[str, "The sections of the wording and the manual relied on"],
    reason: Annotated[str, "Two or three plain sentences for a colleague"],
    runtime: ToolRuntime[ClaimContext],
) -> str:
    """Record the decision on your claim, once; an approval over the limit waits."""
    claim_id = runtime.context.claim_id
    return json.dumps(api.record_decision(claim_id, decision, payout, section, reason))


CLAIM_TOOLS = [
    get_claim,
    get_policy,
    get_claim_history,
    search_documents,
    read_section,
    record_decision,
    calculate_payout,
]
