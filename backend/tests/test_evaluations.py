from pathlib import Path

import pytest

from backend.database import seed
from backend.evaluations import score_claim, scores
from backend.models import RunClaim
from backend.tests.claim_requests import decide, sign_off, start

EVALUATION = {
    "concurrency": 5,
    "evaluation_set": "held_out",
    "tiny": True,
    "model": "gpt-6-luna",
    "reasoning_effort": "low",
}


@pytest.mark.parametrize("evaluation_set", ["evaluation", "held_out"])
@pytest.mark.parametrize("tiny", [False, True])
def test_evaluations_get_fresh_copies_and_never_change_queue(
    client, evaluation_set, tiny
):
    queue = client.get("/api/claims").json()
    request = EVALUATION | {"evaluation_set": evaluation_set, "tiny": tiny}
    first = client.post("/api/runs", json=request).json()
    second = client.post("/api/runs", json=request).json()
    ids = {claim["claim_id"] for claim in first["claims"]}
    assert len(ids) == (5 if tiny else 25)
    assert ids.isdisjoint(claim["claim_id"] for claim in second["claims"])
    assert ids.isdisjoint(claim["claim_id"] for claim in queue)
    assert client.get("/api/claims").json() == queue

    claim_id = first["claims"][0]["claim_id"]
    copied = client.get(f"/api/claims/{claim_id}").json()
    assert copied["claim_id"] == claim_id
    assert copied["evaluation_copy"]
    assert copied["decision"] is None
    assert (
        not {"tiny", "handler_id", "handler_decision", "difficulty", "source_id"}
        & copied.keys()
    )
    start(client, claim_id)
    decide(client, claim_id, "approve", 1350)
    assert sign_off(client, claim_id, "HND-01").status_code == 403
    assert client.get(f"/api/claims/{claim_id}").json()["payment"] is None
    dispatch = client.post(
        "/api/runs", json=request | {"evaluation_set": None, "tiny": False}
    ).json()
    assert ids.isdisjoint(claim["claim_id"] for claim in dispatch["claims"])
    assert client.get("/api/claims").json() == queue


def test_newest_evaluation_and_stopped_state(client):
    first = client.post("/api/runs", json=EVALUATION).json()
    second = client.post("/api/runs", json=EVALUATION).json()
    client.post("/api/runs/stop")
    listed = client.get("/api/evaluations").json()
    assert [row["run_id"] for row in listed] == [second["run_id"], first["run_id"]]
    assert all(row["status"] == "stopped" for row in listed)
    assert all(row["scores"] is None for row in listed)


def test_scoring_matches_the_hand_calculated_example():
    observations = [
        ("decline", 0, "decline", 0),
        ("approve", 16.01, "approve", 15.01),
        ("approve", 110, "approve", 100),
        ("decline", 0, "approve", 100),
        ("approve", 200, "refer", 0),
        (None, None, "approve", 100),
    ]
    results = [
        score_claim(
            RunClaim(
                claim_id=f"EVAL-{i}",
                status="decided",
                decision=decision,
                payout=payout,
                payment_due=False,
                reason=None,
                model_cost=0.01,
                active_seconds=5,
            ),
            expected,
            expected_payout,
        )
        for i, (decision, payout, expected, expected_payout) in enumerate(observations)
    ]
    assert scores(results, 0.06, 12).model_dump() == {
        "decision_accuracy": 3 / 6,
        "accuracy": 2 / 6,
        "cost_of_mistakes": 1761,
        "straight_through": 5 / 6,
        "model_cost_per_claim": 0.01,
        "seconds_per_claim": 5,
        "seconds": 12,
    }
    assert results[-1].agent_decision == "refer"
    assert results[-1].agent_payout == 0


def test_seed_clears_the_scoreboard(client, database: Path):
    client.post("/api/runs", json=EVALUATION)
    assert len(client.get("/api/evaluations").json()) == 1
    seed(database)
    assert client.get("/api/evaluations").json() == []
    assert len(client.get("/api/claims").json()) == 25


def test_run_metrics_require_claim_membership(client):
    run = client.post("/api/runs", json=EVALUATION).json()
    response = client.put(
        "/api/claims/CLM-1001/work-time",
        json={
            "run_id": run["run_id"],
            "thread_id": "unrelated",
            "attempt": 1,
            "segment_id": "segment",
            "seconds": 1,
        },
    )
    assert response.status_code == 404
