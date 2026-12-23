from concurrent.futures import ThreadPoolExecutor

import pytest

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
