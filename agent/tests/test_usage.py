from langchain_core.messages import AIMessage
from sqlalchemy import select

from agent import api, claim_work, harness
from agent.usage import model_usage
from backend.database import engine, work_time
from backend.database import model_usage as usage_table


def test_openai_override(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("MODEL_NAME", "gpt-6-sol")
    llm = harness.model()
    assert llm.model_name == "gpt-6-sol"
    assert llm.reasoning is None
    assert llm.use_responses_api


def test_cost_uses_openai_token_categories():
    response = AIMessage(
        content="Claim worked",
        usage_metadata={
            "input_tokens": 2_000,
            "output_tokens": 100,
            "total_tokens": 2_100,
            "input_token_details": {"cache_read": 1_000, "cache_creation": 500},
        },
    )
    cost = model_usage(response, "gpt-6-luna")["cost"]
    assert cost == (50 + 10 + 62.5 + 50) / 1_000_000
    assert model_usage(response, "unknown")["cost"] is None
    assert model_usage(AIMessage(content=""), "gpt-6-luna")["cost"] is None


def test_accounting_replays_do_not_double_count():
    claim_id = "CLM-1001"
    identity = {
        "segment_id": "segment",
        "run_id": None,
        "thread_id": "thread",
        "attempt": 1,
    }
    usage = {
        "response_id": "response",
        "model": "gpt-6-luna",
        "input_tokens": 100,
        "cached_input_tokens": 0,
        "cache_write_tokens": 0,
        "output_tokens": 10,
        "cost": 0.000015,
    }
    api.record_model_usage(claim_id, identity | usage)
    api.record_model_usage(claim_id, identity | usage)
    for seconds in (2, 4, 3):
        api.record_work_time(claim_id, identity | {"seconds": seconds})
    with engine().connect() as db:
        assert db.execute(select(usage_table.c.cost)).scalar_one() == usage["cost"]
        assert db.execute(select(work_time.c.seconds)).scalar_one() == 4


def test_work_elapsed_excludes_time_between_runs(monkeypatch):

    claim_id = "CLM-1001"
    first_run = api.start_run(1, None, False, "gpt-6-luna", "low")["run_id"]
    second_run = api.start_run(1, None, False, "gpt-6-luna", "low")["run_id"]
    monkeypatch.setattr(claim_work, "monotonic", lambda: 10)
    claim_work.ClaimWork(claim_id, first_run, "thread", 1, started=7).record_time()
    monkeypatch.setattr(claim_work, "monotonic", lambda: 100)
    claim_work.ClaimWork(claim_id, second_run, "thread", 1, started=98).record_time()
    claim_work.ClaimWork(claim_id, None, "thread", 1, started=99).record_time()
    with engine().connect() as db:
        segments = dict(
            db.execute(select(work_time.c.run_id, work_time.c.seconds)).all()
        )
    assert segments == {first_run: 3, second_run: 2, None: 1}
