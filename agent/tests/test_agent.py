from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatResult
from pydantic import Field, SecretStr, ValidationError

from agent import __main__ as cli
from agent import main
from backend.main import create_app

CLAIM_ID = "CLM-1001"
CLAIM = f"/api/claims/{CLAIM_ID}"
THREAD = "test-run"
SENTENCES = ["The delay is covered.", "The receipts establish eligible costs."]


class StubModel(GenericFakeChatModel):
    seen: list[BaseMessage] = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.seen[:] = messages
        return super()._generate(messages, stop, run_manager, **kwargs)


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with TestClient(create_app(tmp_path / "test.sqlite3")) as test_client:

        def dispatch(request: httpx.Request) -> httpx.Response:
            response = test_client.request(
                request.method,
                request.url.raw_path.decode(),
                content=request.content,
                headers=dict(request.headers),
            )
            return httpx.Response(
                response.status_code,
                headers=dict(response.headers),
                content=response.content,
            )

        def connect() -> httpx.Client:
            return httpx.Client(
                base_url="http://testserver", transport=httpx.MockTransport(dispatch)
            )

        monkeypatch.setattr(main, "backend", connect)
        monkeypatch.setattr(cli, "backend", connect)
        yield test_client


def tool_call(name: str, **args: Any) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": name}])


def scripted(outcome: str, cents: int | None) -> list[AIMessage]:
    return [
        tool_call("read_claim"),
        tool_call("read_policy_wording"),
        tool_call(
            "Recommendation",
            outcome=outcome,
            amount_cents=cents,
            reason_sentences=SENTENCES,
            policy_section="3. Trip Delay",
        ),
    ]


@pytest.mark.parametrize(
    ("outcome", "cents", "expected"),
    [
        ("approve", 42_000, ("decided", "Approved")),
        (
            "approve",
            100_001,
            ("waiting_for_sign_off", "Approved (waiting for sign-off)"),
        ),
        ("decline", None, ("decided", "Declined")),
        ("refer", None, ("decided", "Referred")),
    ],
)
def test_run(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
    cents: int | None,
    expected: tuple[str, str],
):
    status, label = expected

    def replies():
        messages = scripted(outcome, cents)
        yield messages[0]
        activity = client.get(f"{CLAIM}/activity").json()
        assert [step["message"] for step in activity] == [
            "Run started.",
            "Read the claim, policy, and customer history.",
        ]
        assert all(step["occurred_at"].endswith("Z") for step in activity)
        assert client.get(CLAIM).json()["status"] == "in_progress"
        yield from messages[1:]

    stub = StubModel(messages=replies())

    def model_for_run(thread_id: str) -> StubModel:
        assert thread_id == THREAD
        return stub

    monkeypatch.setattr(main, "model", model_for_run)
    assert main.run(CLAIM_ID, THREAD) == label
    instructions = client.get("/api/agent/instructions").json()["text"]
    assert any(
        isinstance(msg, SystemMessage) and msg.text == instructions for msg in stub.seen
    )
    results = {msg.name: msg.text for msg in stub.seen if isinstance(msg, ToolMessage)}
    assert "POL-2001" in results["read_claim"]
    assert "CLM-0412" in results["read_claim"]
    assert "UnderCover Premium" in results["read_claim"]
    assert "Meridian Air cancellation notice" in results["read_claim"]
    assert (
        results["read_policy_wording"]
        == client.get("/api/policy-wording").json()["text"]
    )
    claim = client.get(CLAIM).json()
    assert claim["status"] == status
    assert claim["decision"] == {
        "outcome": outcome,
        "approved_amount_cents": cents,
        "explanation": " ".join(SENTENCES),
        "policy_section": "3. Trip Delay",
    }
    if label == "Approved":
        assert claim["payment"]["amount_cents"] == cents
    else:
        assert claim["payment"] is None


def test_failed_run_can_retry_with_a_new_thread(client: TestClient):
    with pytest.raises(ValueError, match="read both sources"):
        main.run(CLAIM_ID, THREAD, StubModel(messages=iter(["Missing evidence."])))
    assert client.get(CLAIM).json()["status"] == "waiting"
    assert (
        client.get(f"{CLAIM}/activity").json()[-1]["message"].startswith("Run failed.")
    )
    assert (
        client.post(
            f"{CLAIM}/activity", json={"thread_id": THREAD, "step": "claim_read"}
        ).status_code
        == 409
    )
    assert (
        main.run(CLAIM_ID, "retry", StubModel(messages=iter(scripted("refer", None))))
        == "Referred"
    )
    steps = client.get(f"{CLAIM}/activity").json()
    assert {step["thread_id"] for step in steps} == {THREAD, "retry"}
    assert client.post(f"{CLAIM}/fail", json={"thread_id": THREAD}).status_code == 409
    assert client.get("/api/claims/missing/activity").status_code == 404


def test_payment_failure_keeps_decision(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    request = client.request

    def fail_payment(method: str, path: str, **kwargs: Any):
        if method == "POST" and path.endswith("/payment"):
            raise httpx.ConnectError("Payment temporarily unavailable.")
        return request(method, path, **kwargs)

    monkeypatch.setattr(client, "request", fail_payment)
    with pytest.raises(httpx.ConnectError):
        main.run(
            CLAIM_ID, THREAD, StubModel(messages=iter(scripted("approve", 42_000)))
        )
    claim = client.get(CLAIM).json()
    assert claim["status"] == "decided"
    assert claim["decision"]["outcome"] == "approve"
    assert claim["payment"] is None
    assert (
        client.get(f"{CLAIM}/activity")
        .json()[-1]["message"]
        .startswith("Payment failed.")
    )
    monkeypatch.setattr(client, "request", request)
    paid = client.post(f"{CLAIM}/payment", json={"amount_cents": 42_000})
    assert paid.status_code == 200
    assert (
        paid.json()
        == client.post(f"{CLAIM}/payment", json={"amount_cents": 42_000}).json()
    )


def test_model_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "old-provider-key")
    with pytest.raises(ValueError, match="OPENCODE_API_KEY"):
        main.model(THREAD)

    monkeypatch.setenv("OPENCODE_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    default = main.model(THREAD)
    assert default.model_name == "gpt-6-luna"
    assert default.reasoning_effort == "low"
    assert default.openai_api_base == "https://opencode.ai/inference/go/openai/v1"
    assert default.use_responses_api is False
    assert isinstance(default.openai_api_key, SecretStr)
    assert default.openai_api_key.get_secret_value() == "test-key"

    monkeypatch.setenv("MODEL_NAME", "gpt-5.6-luna")
    override = main.model(THREAD)
    assert override.model_name == "gpt-5.6-luna"
    assert override.reasoning_effort is None


def test_go_session_headers_on_http_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENCODE_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    requests: list[httpx2.Request] = []

    def respond(
        _client: httpx2.Client, request: httpx2.Request, **_: Any
    ) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(
            200,
            request=request,
            json={
                "id": "test",
                "model": "gpt-6-luna",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "Ready."},
                    }
                ],
            },
        )

    monkeypatch.setattr(httpx2.Client, "send", respond)
    first_run = main.model("first-run")
    first_run.invoke("First step.")
    first_run.invoke("Second step.")
    main.model("another-run").invoke("First step of another run.")

    assert [request.headers["x-opencode-session"] for request in requests] == [
        "first-run",
        "first-run",
        "another-run",
    ]
    assert {request.headers["user-agent"] for request in requests} == {
        "UnderCover-Agent/0.1.0"
    }
    assert {str(request.url) for request in requests} == {
        "https://opencode.ai/inference/go/openai/v1/chat/completions"
    }


def test_recommendation_amount_must_match_outcome() -> None:
    with pytest.raises(ValidationError, match="positive payout only for approvals"):
        main.Recommendation(
            outcome="decline",
            amount_cents=42_000,
            reason_sentences=SENTENCES,
            policy_section="3. Trip Delay",
        )


def test_cli_queue_order_and_failure(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    client.post("/api/claims/CLM-1002/start", json={"thread_id": "already-working"})
    queue = client.get("/api/claims").json()
    seen: list[tuple[str, str]] = []

    def stub(claim_id: str, thread_id: str) -> str:
        seen.append((claim_id, thread_id))
        if claim_id == CLAIM_ID:
            raise ValueError("Scripted failure.")
        return "Referred"

    monkeypatch.setattr(cli, "run", stub)
    assert cli.main([]) == 1
    assert [claim_id for claim_id, _ in seen] == [
        item["claim_id"] for item in queue if item["status"] == "waiting"
    ]
    assert len({thread for _, thread in seen}) == len(seen)
    captured = capsys.readouterr()
    assert "CLM-1001: Scripted failure." in captured.err
    assert "CLM-1003: Referred" in captured.out
    seen.clear()
    assert cli.main(["CLM-1003"]) == 0
    assert [claim_id for claim_id, _ in seen] == ["CLM-1003"]


def test_cli_unknown_claim_and_invalid_usage(
    client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["unknown"]) == 1
    assert "unknown: Claim not found." in capsys.readouterr().err
    with pytest.raises(SystemExit) as result:
        cli.main(["one", "two"])
    assert result.value.code == 2


def test_cli_empty_queue_and_backend_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "waiting_claims", lambda: [])
    assert cli.main([]) == 0
    assert "No waiting claims." in capsys.readouterr().out

    def disconnected():
        raise httpx.ConnectError("Backend unavailable.")

    monkeypatch.setattr(cli, "waiting_claims", disconnected)
    assert cli.main([]) == 1
    assert "Could not load the queue." in capsys.readouterr().err
