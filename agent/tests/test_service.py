from concurrent.futures import ThreadPoolExecutor
from threading import Event

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from agent import api, harness, service
from agent.tests.stub_model import call, stub


def test_admission_is_shared_and_released(monkeypatch, client):
    started = Event()
    release = Event()
    acknowledged = Event()

    def dispatch(run_id, concurrency, work):
        assert len(api.list_run_claims(run_id)) == 25
        assert concurrency == 3
        started.set()
        assert release.wait(5)

    monkeypatch.setattr(service, "dispatch", dispatch)
    monkeypatch.setattr(harness, "model", stub)
    monkeypatch.delenv("MODEL_NAME", raising=False)

    async def observe(scope, receive, send):
        async def send_and_observe(message):
            await send(message)
            if (
                scope["path"] == "/api/dispatches"
                and message["type"] == "http.response.body"
            ):
                acknowledged.set()

        await service.app(scope, receive, send_and_observe)

    agent = TestClient(observe)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(agent.post, "/api/dispatches", json={"concurrency": 3})
        try:
            assert started.wait(5)
            assert acknowledged.is_set()
            assert (
                agent.post("/api/dispatches", json={"concurrency": 3}).status_code
                == 409
            )
            refused = agent.post(
                "/api/evaluations",
                json={
                    "concurrency": 5,
                    "evaluation_set": "held_out",
                    "tiny": True,
                },
            )
            assert refused.status_code == 409
        finally:
            release.set()
        assert future.result().status_code == 202
    assert client.get("/api/runs/latest").json()["status"] == "finished"
    assert agent.post("/api/dispatches", json={"concurrency": 3}).status_code == 202


def test_service_startup_marks_old_run_stopped(client):
    api.start_run(3, None, False, "gpt-6-luna", "low")
    with TestClient(service.app):
        assert client.get("/api/runs/latest").json()["status"] == "stopped"


def test_failed_dispatch_releases_admission(monkeypatch, client):
    def fail(*_):
        raise RuntimeError("Dispatch failed")

    monkeypatch.setattr(service, "dispatch", fail)
    monkeypatch.setattr(harness, "model", stub)
    agent = TestClient(service.app)
    for _ in range(2):
        assert agent.post("/api/dispatches", json={"concurrency": 3}).status_code == 202
        assert client.get("/api/runs/latest").json()["status"] == "stopped"


def test_held_evaluation_finishes_and_clears_its_graph(monkeypatch, client):

    queue = api.list_claims()

    def work_one(run_id, concurrency, _work):
        claim_id = api.list_run_claims(run_id)[0]
        model = stub(
            call(
                "record_decision",
                decision="approve",
                payout=1350,
                section="Section 1",
                reason="Covered by the policy.",
            ),
            AIMessage(content="Approved."),
        )
        harness.work_run_claim(claim_id, run_id, model)

    monkeypatch.setattr(service, "dispatch", work_one)
    monkeypatch.setattr(harness, "model", stub)
    agent = TestClient(service.app)
    response = agent.post(
        "/api/evaluations",
        json={
            "concurrency": 1,
            "evaluation_set": "evaluation",
            "tiny": True,
        },
    )
    assert response.status_code == 202
    evaluation = client.get("/api/evaluations").json()[0]
    assert evaluation["status"] == "finished"
    details = client.get(f"/api/evaluations/{evaluation['run_id']}").json()
    claim = details["claims"][0]
    assert (claim["agent_decision"], claim["agent_payout"]) == ("approve", 1350)
    assert claim["status"] == "waiting_for_sign_off"
    thread = api.get_claim(claim["claim_id"])["thread_id"]
    config = harness.thread_config(claim["claim_id"], thread)
    assert harness.checkpointer().get_tuple(config) is None
    assert api.list_claims() == queue


def test_stopped_evaluation_cleanup_spares_live_claim_threads(client):
    run = api.start_run(1, "evaluation", True, "gpt-6-luna", "low")
    copy = api.list_run_claims(run["run_id"])[0]

    def replies():
        return stub(
            call(
                "record_decision",
                decision="approve",
                payout=1350,
                section="Section 1",
                reason="Covered by the policy.",
            ),
            AIMessage(content="Approved."),
        )

    harness.work_run_claim(copy, run["run_id"], replies())
    harness.work_claim("CLM-1001", harness.claim_agent(replies()))
    checkpointer = harness.checkpointer()

    def checkpoint_for(claim):
        thread = api.get_claim(claim)["thread_id"]
        return checkpointer.get_tuple(harness.thread_config(claim, thread))

    assert checkpoint_for(copy) is not None
    assert checkpoint_for("CLM-1001") is not None
    with TestClient(service.app):
        evaluation = client.get(f"/api/evaluations/{run['run_id']}").json()
        assert evaluation["status"] == "stopped"
    assert checkpoint_for(copy) is None
    assert checkpoint_for("CLM-1001") is not None


def test_active_evaluation_refuses_dispatch(monkeypatch):
    admitted = Event()
    release = Event()

    def dispatch(run_id, concurrency, work):
        assert len(api.list_run_claims(run_id)) == 5
        admitted.set()
        assert release.wait(5)

    monkeypatch.setattr(service, "dispatch", dispatch)
    monkeypatch.setattr(harness, "model", stub)
    agent = TestClient(service.app)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            agent.post,
            "/api/evaluations",
            json={"concurrency": 3, "evaluation_set": "held_out", "tiny": True},
        )
        try:
            assert admitted.wait(5)
            assert (
                agent.post("/api/dispatches", json={"concurrency": 3}).status_code
                == 409
            )
        finally:
            release.set()
        assert future.result().status_code == 202
