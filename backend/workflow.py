"""Claim decisions, handler sign-off, and simulated payments."""

import sqlite3
from typing import Annotated, Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from backend.store import Store, claim_row, claim_state

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Cents = Annotated[int, Field(strict=True, gt=0, le=9_007_199_254_740_991)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RunInput(Input):
    thread_id: Text


class DecisionDetails(Input):
    explanation: Text
    policy_section: Text


class Approval(DecisionDetails):
    outcome: Literal["approve"]
    amount_cents: Cents


class NonApproval(DecisionDetails):
    outcome: Literal["decline", "refer"]


class DecisionInput(RunInput):
    decision: Annotated[Approval | NonApproval, Field(discriminator="outcome")]


class PaymentInput(Input):
    amount_cents: Cents


class SignOffInput(Input):
    handler_id: Text


def require_claim(conn: sqlite3.Connection, claim_id: str) -> sqlite3.Row:
    row = claim_row(conn, claim_id)
    if row is None:
        raise HTTPException(404, "Claim not found.")
    return row


def active_claim(
    conn: sqlite3.Connection, claim_id: str, thread_id: str
) -> sqlite3.Row:
    row = require_claim(conn, claim_id)
    if row["status"] != "in_progress" or row["thread_id"] != thread_id:
        raise HTTPException(409, "This thread has no active run for the claim.")
    return row


def log_step(
    conn: sqlite3.Connection, claim_id: str, thread_id: str, message: str
) -> None:
    conn.execute(
        "INSERT INTO activity (claim_id, thread_id, message) VALUES (?, ?, ?)",
        (claim_id, thread_id, message),
    )


def start(store: Store, claim_id: str, run: RunInput) -> dict[str, Any]:
    with store.connect(write=True) as conn:
        row = require_claim(conn, claim_id)
        if row["status"] != "waiting":
            raise HTTPException(409, "Only waiting claims can be started.")
        conn.execute(
            """
            INSERT INTO claim_runs (claim_id, thread_id) VALUES (?, ?)
            ON CONFLICT (claim_id) DO UPDATE SET thread_id = excluded.thread_id
            """,
            (claim_id, run.thread_id),
        )
        conn.execute(
            "UPDATE claims SET status = 'in_progress' WHERE claim_id = ?", (claim_id,)
        )
        log_step(conn, claim_id, run.thread_id, "Run started.")
        return claim_state(require_claim(conn, claim_id))


def decide(store: Store, claim_id: str, entry: DecisionInput) -> dict[str, Any]:
    with store.connect(write=True) as conn:
        row = active_claim(conn, claim_id, entry.thread_id)
        decision = entry.decision
        amount = decision.amount_cents if isinstance(decision, Approval) else None
        status = "decided"
        if amount is not None and amount > row["approval_limit_cents"]:
            status = "waiting_for_sign_off"
        conn.execute(
            """
            UPDATE claim_runs SET outcome = ?, explanation = ?, policy_section = ?,
                approved_amount_cents = ? WHERE claim_id = ?
            """,
            (
                decision.outcome,
                decision.explanation,
                decision.policy_section,
                amount,
                claim_id,
            ),
        )
        conn.execute(
            "UPDATE claims SET status = ? WHERE claim_id = ?", (status, claim_id)
        )
        log_step(conn, claim_id, entry.thread_id, "Decision recorded.")
        return claim_state(require_claim(conn, claim_id))


def record_payment(conn: sqlite3.Connection, row: sqlite3.Row, amount: int) -> None:
    if row["outcome"] != "approve" or row["approved_amount_cents"] != amount:
        raise HTTPException(409, "The payment must match an approved payout.")
    if amount > row["approval_limit_cents"] and row["signed_off_by"] is None:
        raise HTTPException(409, "A handler must sign off before payment.")
    inserted = conn.execute(
        """
        INSERT INTO payments (claim_id, amount_cents) VALUES (?, ?)
        ON CONFLICT (claim_id) DO NOTHING
        """,
        (row["claim_id"], amount),
    )

    if inserted.rowcount:
        log_step(conn, row["claim_id"], row["thread_id"], "Simulated payment recorded.")


def pay(store: Store, claim_id: str, payment: PaymentInput) -> dict[str, Any]:
    with store.connect(write=True) as conn:
        record_payment(conn, require_claim(conn, claim_id), payment.amount_cents)
        return claim_state(require_claim(conn, claim_id))


def list_handlers(store: Store) -> list[dict[str, str]]:
    with store.connect() as conn:
        rows = conn.execute(
            """
            SELECT handler_id, name FROM handlers
            WHERE can_approve_over_limit = 1 ORDER BY handler_id
            """
        )
        return [dict(row) for row in rows]


def sign_off(store: Store, claim_id: str, entry: SignOffInput) -> dict[str, Any]:
    with store.connect(write=True) as conn:
        row = require_claim(conn, claim_id)
        handler = conn.execute(
            """
            SELECT handler_id FROM handlers
            WHERE handler_id = ? AND can_approve_over_limit = 1
            """,
            (entry.handler_id,),
        ).fetchone()
        if handler is None:
            raise HTTPException(404, "Eligible handler not found.")
        if row["signed_off_by"] is not None:
            return claim_state(row)
        if row["status"] != "waiting_for_sign_off":
            raise HTTPException(409, "This claim is not waiting for sign-off.")
        conn.execute(
            "UPDATE claim_runs SET signed_off_by = ? WHERE claim_id = ?",
            (entry.handler_id, claim_id),
        )
        conn.execute(
            "UPDATE claims SET status = 'decided' WHERE claim_id = ?", (claim_id,)
        )
        signed = require_claim(conn, claim_id)
        record_payment(conn, signed, signed["approved_amount_cents"])
        return claim_state(require_claim(conn, claim_id))


class ProgressInput(RunInput):
    step: Literal["claim_read", "wording_read"]


def report_progress(store: Store, claim_id: str, entry: ProgressInput) -> None:
    with store.connect(write=True) as conn:
        active_claim(conn, claim_id, entry.thread_id)
        messages = {
            "claim_read": "Read the claim, policy, and customer history.",
            "wording_read": "Read the policy wording.",
        }
        log_step(conn, claim_id, entry.thread_id, messages[entry.step])


def list_activity(store: Store, claim_id: str) -> list[dict[str, Any]]:
    with store.connect() as conn:
        require_claim(conn, claim_id)
        rows = conn.execute(
            """
            SELECT id, thread_id, message, occurred_at
            FROM activity WHERE claim_id = ? ORDER BY id
            """,
            (claim_id,),
        )
        return [dict(row) for row in rows]


def fail_run(store: Store, claim_id: str, entry: RunInput) -> None:
    with store.connect(write=True) as conn:
        row = require_claim(conn, claim_id)
        if row["thread_id"] != entry.thread_id:
            raise HTTPException(409, "This thread has no active run for the claim.")
        if row["status"] == "in_progress":
            conn.execute(
                "UPDATE claims SET status = 'waiting' WHERE claim_id = ?", (claim_id,)
            )
            log_step(
                conn, claim_id, entry.thread_id, "Run failed. The claim can be retried."
            )
        elif (
            row["outcome"] == "approve"
            and row["status"] == "decided"
            and not row["paid_at"]
        ):
            log_step(
                conn,
                claim_id,
                entry.thread_id,
                "Payment failed. The decision was kept.",
            )
