import sqlite3
from concurrent.futures import ThreadPoolExecutor
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.store import Store

CLAIM = "/api/claims/CLM-1001"
RUN = {"thread_id": "thread-1"}
REASON = {
    "explanation": "Receipts document the costs. The policy covers this delay.",
    "policy_section": "3. Trip Delay",
}


def start(client: TestClient) -> None:
    response = client.post(f"{CLAIM}/start", json=RUN)
    assert response.status_code == 200
    assert response.json()["status"] == "in_progress"


def approve(client: TestClient, amount_cents: int):
    decision = {**REASON, "outcome": "approve", "amount_cents": amount_cents}
    return client.post(f"{CLAIM}/decision", json={**RUN, "decision": decision})


def test_thread_and_decision_are_guarded(client: TestClient) -> None:
    assert client.post("/api/claims/unknown/start", json=RUN).status_code == 404
    start(client)
    assert client.post(f"{CLAIM}/start", json=RUN).status_code == 409
    wrong = {"thread_id": "other", "decision": {**REASON, "outcome": "refer"}}
    assert client.post(f"{CLAIM}/decision", json=wrong).status_code == 409
    assert client.get(CLAIM).json()["decision"] is None
    assert approve(client, 1_000).status_code == 200
    assert approve(client, 2_000).status_code == 409
    assert client.get(CLAIM).json()["decision"]["approved_amount_cents"] == 1_000


@pytest.mark.parametrize(
    ("amount", "status"),
    [(99_999, "decided"), (100_000, "decided"), (100_001, "waiting_for_sign_off")],
)
def test_approval_boundary(client: TestClient, amount: int, status: str) -> None:
    assert (
        client.post(f"{CLAIM}/payment", json={"amount_cents": amount}).status_code
        == 409
    )
    start(client)
    response = approve(client, amount)
    assert response.status_code == 200
    assert response.json()["status"] == status
    assert response.json()["decision"] == {
        **REASON,
        "outcome": "approve",
        "approved_amount_cents": amount,
    }
    assert client.get(CLAIM).json()["payment"] is None


@pytest.mark.parametrize("outcome", ["decline", "refer"])
def test_nonapproval_cannot_pay(client: TestClient, outcome: str) -> None:
    start(client)
    response = client.post(
        f"{CLAIM}/decision", json={**RUN, "decision": {**REASON, "outcome": outcome}}
    )
    assert response.status_code == 200
    assert response.json()["status"] == "decided"
    assert response.json()["decision"] == {
        **REASON,
        "outcome": outcome,
        "approved_amount_cents": None,
    }
    assert client.post(f"{CLAIM}/payment", json={"amount_cents": 10}).status_code == 409
    assert client.get(CLAIM).json()["payment"] is None


@pytest.mark.parametrize("value", [0, -1, 1.5, "100", True, None, 2**63])
def test_invalid_amount(client: TestClient, value: object) -> None:
    start(client)
    response = client.post(
        f"{CLAIM}/decision",
        json={
            **RUN,
            "decision": {**REASON, "outcome": "approve", "amount_cents": value},
        },
    )
    assert response.status_code == 422
    assert (
        client.post(f"{CLAIM}/payment", json={"amount_cents": value}).status_code == 422
    )


def test_payment_is_idempotent_under_concurrent_requests(client: TestClient) -> None:
    start(client)
    assert approve(client, 99_999).status_code == 200
    assert (
        client.post(f"{CLAIM}/payment", json={"amount_cents": 99_998}).status_code
        == 409
    )

    def pay(_: int):
        return client.post(f"{CLAIM}/payment", json={"amount_cents": 99_999})

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(pay, range(2))
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert first.json()["payment"]["amount_cents"] == 99_999
    store = cast("Store", cast("FastAPI", client.app).state.store)
    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1


def test_sign_off_guards_and_pays_exact_amount(client: TestClient) -> None:
    handler = {"handler_id": "HND-01", "name": "Dana Whitfield"}
    assert handler in client.get("/api/handlers").json()
    assert (
        client.post(f"{CLAIM}/sign-off", json={"handler_id": "HND-01"}).status_code
        == 409
    )
    start(client)
    approve(client, 100_001)
    for amount in (100_001, 100_000):
        assert (
            client.post(f"{CLAIM}/payment", json={"amount_cents": amount}).status_code
            == 409
        )
    assert (
        client.post(f"{CLAIM}/sign-off", json={"handler_id": "invalid"}).status_code
        == 404
    )
    assert client.get(CLAIM).json()["payment"] is None
    response = client.post(f"{CLAIM}/sign-off", json={"handler_id": "HND-01"})
    assert response.status_code == 200
    assert response.json()["status"] == "decided"
    assert response.json()["payment"]["amount_cents"] == 100_001
    assert response.json()["sign_off"] == handler
    assert (
        client.post(f"{CLAIM}/sign-off", json={"handler_id": "HND-02"}).json()
        == response.json()
    )
    assert (
        client.post(f"{CLAIM}/payment", json={"amount_cents": 100_001}).json()
        == response.json()
    )


def test_failed_payment_rolls_back_sign_off(client: TestClient) -> None:
    start(client)
    approve(client, 100_001)
    store = cast("Store", cast("FastAPI", client.app).state.store)
    with store.connect() as conn:
        conn.execute(
            """
            CREATE TRIGGER fail_payment BEFORE INSERT ON payments
            BEGIN SELECT RAISE(ABORT, 'payment write failed'); END
            """
        )
    with pytest.raises(sqlite3.IntegrityError, match="payment write failed"):
        client.post(f"{CLAIM}/sign-off", json={"handler_id": "HND-01"})
    state = client.get(CLAIM).json()
    assert state["status"] == "waiting_for_sign_off"
    assert state["sign_off"] is None
    assert state["payment"] is None
