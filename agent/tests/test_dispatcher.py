from collections import Counter
from functools import partial
from threading import Barrier, Lock

import pytest
from langchain_core.exceptions import ModelRateLimitError, ModelTimeoutError
from langchain_core.messages import AIMessage
from langgraph.types import RetryPolicy

from agent import __main__ as cli
from agent import api, dispatcher, harness
from agent.tests.stub_model import call, stub


@pytest.fixture(autouse=True)
def fast_backoff(monkeypatch):
    monkeypatch.setattr(
        dispatcher,
        "RetryPolicy",
        lambda **settings: RetryPolicy(
            initial_interval=0.001, jitter=False, **settings
        ),
    )


@pytest.mark.parametrize("limit", [1, 3, 25])
def test_bounded_parallel_workers(monkeypatch, limit):
    ids = [f"CLM-{i}" for i in range(25)]
    monkeypatch.setattr(api, "list_run_claims", lambda _: ids)
    barrier = Barrier(limit)
    lock = Lock()
    started = []
    active = 0
    peak = 0

    def work(claim_id, run_id):
        nonlocal active, peak
        assert run_id == "run"
        with lock:
            started.append(claim_id)
            active += 1
            peak = max(peak, active)
            first_batch = len(started) <= limit
        if first_batch:
            barrier.wait(timeout=10)
        with lock:
            active -= 1

    dispatcher.dispatch("run", limit, work)
    assert sorted(started) == sorted(ids)
    assert peak == limit
    if limit == 1:
        assert started == ids


def test_empty_dispatch(monkeypatch):
    monkeypatch.setattr(api, "list_run_claims", lambda _: [])
    dispatcher.dispatch("empty", 3, lambda *_: pytest.fail("unexpected worker"))


def record(decision="decline", payout=0):
    return call(
        "record_decision",
        decision=decision,
        payout=payout,
        section="Section 1",
        reason="The policy does not cover this claim.",
    )


@pytest.mark.parametrize("error", [ModelRateLimitError, ModelTimeoutError])
def test_transient_error_resumes_existing_attempt(monkeypatch, error):
    run_id = api.start_run(1, None, False, "gpt-6-luna", "low")["run_id"]
    monkeypatch.setattr(api, "list_run_claims", lambda _: ["CLM-1001"])
    model = stub(
        call("get_claim"),
        error("wait"),
        record("approve", 420),
        AIMessage(content="Done"),
    )
    dispatcher.dispatch(run_id, 1, partial(harness.work_run_claim, llm=model))
    claim = api.get_claim("CLM-1001")
    assert claim["attempts"] == 1
    assert claim["payment"]["amount"] == 420
    assert len(model.prompts[1]) == len(model.prompts[2])


def test_exhausted_worker_leaves_claim_for_later(monkeypatch):
    run_id = api.start_run(2, None, False, "gpt-6-luna", "low")["run_id"]
    ids = ["CLM-1001", "CLM-1002"]
    monkeypatch.setattr(api, "list_run_claims", lambda _: ids)
    models = {
        ids[0]: stub(*(ModelRateLimitError("wait") for _ in range(3))),
        ids[1]: stub(record(), AIMessage(content="Done")),
    }
    dispatcher.dispatch(
        run_id, 2, lambda claim, run: harness.work_run_claim(claim, run, models[claim])
    )
    claim = api.get_claim(ids[0])
    assert (claim["status"], claim["attempts"]) == ("in_progress", 1)
    assert api.get_claim(ids[1])["status"] == "decided"
    harness.work_run_claim(ids[0], run_id, stub(record(), AIMessage(content="Done")))
    recovered = api.get_claim(ids[0])
    assert recovered["attempts"] == 1
    assert recovered["thread_id"] == claim["thread_id"]


def test_other_error_spends_two_attempts():
    run_id = api.start_run(1, None, False, "gpt-6-luna", "low")["run_id"]
    errors = Counter()

    def failure():
        for label in ("first", "second"):
            errors[label] += 1
            yield RuntimeError(label)

    harness.work_run_claim("CLM-1001", run_id, stub(*failure()))
    claim = api.get_claim("CLM-1001")
    assert (claim["status"], claim["attempts"]) == ("left_for_handler", 2)


def test_dispatch_skips_a_sign_off_resume():
    with harness.reserve_claim("CLM-1001", wait=True):
        harness.work_run_claim("CLM-1001", "run", stub())
    assert api.get_claim("CLM-1001")["attempts"] == 0


def test_recovery_before_first_checkpoint():
    run_id = api.start_run(1, None, False, "gpt-6-luna", "low")["run_id"]
    api.start_claim("CLM-1001", "uncheckpointed-claim")
    harness.work_run_claim(
        "CLM-1001", run_id, stub(record(), AIMessage(content="Done"))
    )
    claim = api.get_claim("CLM-1001")
    assert (claim["status"], claim["attempts"], claim["thread_id"]) == (
        "decided",
        1,
        "uncheckpointed-claim",
    )


def test_recovery_of_unpaid_approval():
    api.start_claim("CLM-1001", "decision-was-committed")
    api.record_decision("CLM-1001", "approve", 420, "Section 3", "Covered delay.")
    run = api.start_run(1, None, False, "gpt-6-luna", "low")
    assert "CLM-1001" in api.list_run_claims(run["run_id"])
    harness.work_run_claim("CLM-1001", run["run_id"], stub())
    claim = api.get_claim("CLM-1001")
    assert claim["attempts"] == 1
    assert claim["payment"]["amount"] == 420


def test_each_postgres_saver_uses_the_process_pool(monkeypatch):
    pool = object()
    savers = []
    opened = []

    def open_pool(url):
        opened.append(url)
        return pool

    def saver(connection):
        instance = (connection, object())
        savers.append(instance)
        return instance

    monkeypatch.setenv("DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(harness, "_pool", None)
    monkeypatch.setattr(harness, "checkpoint_pool", open_pool)
    monkeypatch.setattr(harness, "PostgresSaver", saver)
    assert harness.checkpointer() is not harness.checkpointer()
    assert [instance[0] for instance in savers] == [pool, pool]
    assert opened == ["postgresql://test"]


def test_cli_refuses_claim_assigned_to_active_dispatch(monkeypatch, capsys):
    api.start_run(3, None, False, "gpt-6-luna", "low")
    monkeypatch.setattr(cli, "model", lambda: pytest.fail("claim already assigned"))
    with pytest.raises(SystemExit) as refused:
        cli.main(["CLM-1001"])
    assert refused.value.code == 1
    assert "A dispatch is already working this claim" in capsys.readouterr().err
