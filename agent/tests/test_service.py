from concurrent.futures import ThreadPoolExecutor
from threading import Event

from fastapi.testclient import TestClient

from agent import api, harness, service
from agent.tests.stub_model import stub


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
