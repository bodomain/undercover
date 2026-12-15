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
    def connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            yield conn

    def initialize(self) -> None:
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
            row = conn.execute(
                "SELECT details, status FROM claims WHERE claim_id = ?", (claim_id,)
            ).fetchone()
        if row is None:
            return None
        return {**json.loads(row["details"]), "status": row["status"]}

    def policy_wording(self) -> str:
        return (self.data_dir / "policy_wording.md").read_text(encoding="utf-8")
