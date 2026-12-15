"""SQLite storage and seed data for the claims pilot."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

SCHEMA = """
CREATE TABLE IF NOT EXISTS claims (
    claim_id TEXT PRIMARY KEY,
    queue_position INTEGER NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'waiting',
    details TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS handlers (
    handler_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    can_approve_over_limit INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS claim_runs (
    claim_id TEXT PRIMARY KEY REFERENCES claims (claim_id),
    thread_id TEXT NOT NULL,
    outcome TEXT,
    explanation TEXT,
    policy_section TEXT,
    approved_amount_cents INTEGER,
    signed_off_by TEXT REFERENCES handlers (handler_id)
);
CREATE TABLE IF NOT EXISTS payments (
    claim_id TEXT PRIMARY KEY REFERENCES claims (claim_id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    paid_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY,
    claim_id TEXT NOT NULL REFERENCES claims (claim_id),
    thread_id TEXT NOT NULL,
    message TEXT NOT NULL,
    occurred_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    approval_limit_cents INTEGER NOT NULL
);
"""


class Store:
    def __init__(self, path: Path, data_dir: Path) -> None:
        self.path = path
        self.data_dir = data_dir

    @contextmanager
    def connect(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            conn.executemany(
                """
                INSERT OR IGNORE INTO claims (claim_id, queue_position, details)
                VALUES (?, ?, ?)
                """,
                (
                    (claim["claim_id"], position, json.dumps(claim))
                    for position, claim in enumerate(self._seed_claims())
                ),
            )
            conn.executemany(
                """
                INSERT OR IGNORE INTO handlers
                    (handler_id, name, can_approve_over_limit)
                VALUES (:handler_id, :name, :can_approve_over_limit)
                """,
                self._read_json("handlers.json"),
            )
            limit = self._read_json("company.json")["payout_approval_limit"]
            conn.execute(
                "INSERT OR IGNORE INTO settings VALUES (1, ?)",
                (int(Decimal(str(limit)) * 100),),
            )

    def _read_json(self, filename: str) -> Any:
        return json.loads((self.data_dir / filename).read_text(encoding="utf-8"))

    def _seed_claims(self) -> Iterator[dict[str, Any]]:
        policies = {
            policy["policy_id"]: policy for policy in self._read_json("policies.json")
        }
        customers = {
            customer["customer_id"]: customer
            for customer in self._read_json("customers.json")
        }
        products = self._read_json("plans.json")
        plans = {plan["plan"]: plan for plan in products["plans"]}
        add_ons = {add_on["add_on"]: add_on for add_on in products["add_ons"]}
        for claim in self._read_json("claims.json"):
            policy = policies[claim["policy_id"]]
            customer = customers[claim["customer_id"]]
            del claim["status"]
            yield {
                **claim,
                "policy": policy,
                "plan": plans[policy["plan"]],
                "add_ons": [add_ons[name] for name in policy["add_ons"]],
                "customer_name": customer["name"],
                "previous_claims": customer["previous_claims"],
            }

    def list_claims(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT claim_id, status,
                    json_extract(details, '$.summary') AS summary,
                    json_extract(details, '$.amount_claimed') AS amount_claimed
                FROM claims ORDER BY queue_position
                """
            )
            return [dict(row) for row in rows]

    def get_claim(self, claim_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = claim_row(conn, claim_id)
        if row is None:
            return None
        return {**json.loads(row["details"]), **claim_state(row)}

    def policy_wording(self) -> str:
        return (self.data_dir / "policy_wording.md").read_text(encoding="utf-8")


def claim_row(conn: sqlite3.Connection, claim_id: str) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT c.claim_id, c.status, c.details, r.thread_id, r.outcome,
            r.explanation, r.policy_section, r.approved_amount_cents,
            r.signed_off_by, h.name AS signer_name,
            p.amount_cents AS paid_amount_cents, p.paid_at,
            s.approval_limit_cents
        FROM claims AS c
        CROSS JOIN settings AS s
        LEFT JOIN claim_runs AS r USING (claim_id)
        LEFT JOIN handlers AS h ON h.handler_id = r.signed_off_by
        LEFT JOIN payments AS p ON p.claim_id = c.claim_id
        WHERE c.claim_id = ?
        """,
        (claim_id,),
    ).fetchone()


def claim_state(row: sqlite3.Row) -> dict[str, Any]:
    decision = None
    if row["outcome"] is not None:
        decision = {
            "outcome": row["outcome"],
            "explanation": row["explanation"],
            "policy_section": row["policy_section"],
            "approved_amount_cents": row["approved_amount_cents"],
        }
    sign_off = None
    if row["signed_off_by"] is not None:
        sign_off = {"handler_id": row["signed_off_by"], "name": row["signer_name"]}
    payment = None
    if row["paid_at"] is not None:
        payment = {"amount_cents": row["paid_amount_cents"], "paid_at": row["paid_at"]}
    return {
        "claim_id": row["claim_id"],
        "status": row["status"],
        "decision": decision,
        "sign_off": sign_off,
        "payment": payment,
    }
