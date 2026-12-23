from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from backend import agent_service
from backend.tests.claim_requests import decide, pay, start

SETTINGS = {
    "concurrency": 3,
    "evaluation_set": None,
    "tiny": False,
    "model": "gpt-6-luna",
    "reasoning_effort": "low",
}


def test_dispatch_membership_and_model(client):
    assert client.get("/api/runs/latest").json() is None
    run = client.post("/api/runs", json=SETTINGS).json()
    assert run["status"] == "running"
    assert (run["model"], run["reasoning_effort"]) == ("gpt-6-luna", "low")
    assert run["summary"] is None
    assert len(run["claims"]) == 25
    ids = client.get(f"/api/runs/{run['run_id']}/claims").json()
    expected = sorted(
        client.get("/api/claims").json(),
        key=lambda c: (c["submitted_on"], c["claim_id"]),
    )
    assert ids == [row["claim_id"] for row in expected]


@pytest.mark.parametrize("concurrency", [0, 26, 1.5])
def test_dispatch_concurrency_validated(client, concurrency):
    assert (
        client.post(
            "/api/runs", json=SETTINGS | {"concurrency": concurrency}
        ).status_code
        == 422
    )


def test_a_finished_run_keeps_its_claim_snapshots(client):
    run_id = client.post("/api/runs", json=SETTINGS).json()["run_id"]
    start(client, "CLM-1001")
    finish = f"/api/runs/{run_id}/finish"
    ended = client.post(finish, json={"status": "finished"}).json()
    assert "CLM-1001 still in progress" in ended["summary"]
    assert client.post(finish, json={"status": "stopped"}).status_code == 409
    client.post("/api/claims/CLM-1001/failure", json={"reason": "Model error"})
    assert client.get("/api/runs/latest").json() == ended


def test_two_starts_compete_for_one_attempt(client):
    def start_claim(number):
        return client.post(
            "/api/claims/CLM-1001/start", json={"thread_id": str(number)}
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(start_claim, range(2)))
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert client.get("/api/claims/CLM-1001").json()["attempts"] == 1


def test_concurrent_replays_keep_one_decision_and_payment(client):

    claim_id = "CLM-1001"
    start(client, claim_id)
    with ThreadPoolExecutor(max_workers=2) as pool:
        decisions = list(
            pool.map(lambda _: decide(client, claim_id, "approve", 420), range(2))
        )
        payments = list(pool.map(lambda _: pay(client, claim_id, 420), range(2)))
    assert all(response.status_code == 200 for response in decisions + payments)
    assert decisions[0].json()["decision"] == decisions[1].json()["decision"]
    assert payments[0].json() == payments[1].json()


@pytest.mark.parametrize("agent_status", [202, 409, 503])
def test_dispatch_is_forwarded_without_creating_a_run(
    client, monkeypatch, agent_status
):

    calls = []

    def post(path, body):
        calls.append((path, body))
        if agent_status == 503:
            raise httpx.ConnectError("unavailable")
        return httpx.Response(agent_status)

    monkeypatch.setattr(agent_service, "post", post)
    response = client.post("/api/dispatches", json={"concurrency": 7})
    assert response.status_code == agent_status
    assert calls == [("/dispatches", {"concurrency": 7})]
    assert client.get("/api/runs/latest").json() is None


def test_mixed_outcome_summary_is_frozen_at_completion(client):
    run_id = client.post("/api/runs", json=SETTINGS).json()["run_id"]
    for claim_id, decision, payout in (
        ("CLM-1001", "approve", 1350),
        ("CLM-1002", "decline", 0),
        ("CLM-1003", "refer", 0),
    ):
        start(client, claim_id)
        decide(client, claim_id, decision, payout)
    start(client, "CLM-1004")
    for _ in range(2):
        start(client, "CLM-1005")
        client.post("/api/claims/CLM-1005/failure", json={"reason": "Model error"})
    work = {
        "segment_id": "work-1",
        "run_id": run_id,
        "thread_id": "t-1",
        "attempt": 1,
    }
    client.put("/api/claims/CLM-1001/work-time", json=work | {"seconds": 2})
    client.put(
        "/api/claims/CLM-1001/model-usage",
        json=work
        | {
            "response_id": "reply-1",
            "model": "gpt-6-luna",
            "cost": 0.01,
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_input_tokens": 0,
            "cache_write_tokens": 0,
        },
    )
    ended = client.post(
        f"/api/runs/{run_id}/finish", json={"status": "finished"}
    ).json()
    assert ended["model_cost"] == 0.01
    assert ended["active_seconds"] == 2
    for line in (
        "1 approved, 1 declined, 1 referred.",
        "CLM-1001 waiting for sign-off on $1,350.00.",
        "CLM-1004 still in progress.",
        "CLM-1005 left for a handler.",
    ):
        assert line in ended["summary"]
    client.post("/api/claims/CLM-1001/sign-off", json={"handler_id": "HND-01"})
    pay(client, "CLM-1001", 1350)
    assert client.get("/api/runs/latest").json() == ended
