"""The UnderCover database, seeded from the business data in data/.

One set of tables and queries serves SQLite and Postgres alike, through SQLAlchemy
Core. The engine is the one on the Supabase session pooler when DATABASE_URL is in
the environment, with every table in the undercover schema, or the SQLite file
otherwise. The free Supabase plan allows few connections at once, so each process
holds at most POOL_SIZE.
"""

import json
import os
from asyncio import Semaphore
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.concurrency import contextmanager_in_threadpool
from sqlalchemy import (
    Boolean,
    Column,
    Connection,
    Engine,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    func,
    select,
    text,
)

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
DOCUMENTS = {"policy_wording": "Policy wording", "claims_manual": "Claims manual"}
SCHEMA = "undercover"
SCHEMA_DDL = f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"'
CLAIM_VIEW_DDL = """
CREATE VIEW claim_view AS
SELECT
    claims.claim_id, claims.record, claims.status, claims.thread_id,
    claims.attempts, claims.signed_off_by, claims.signed_off_at,
    claims.evaluation_run_id,
    customers.name AS customer_name,
    decisions.decision, decisions.payout, decisions.section, decisions.reason,
    decisions.decided_at,
    payments.amount, payments.paid_at,
    payments.signed_off_by AS paid_signed_off_by,
    payments.signed_off_at AS paid_signed_off_at
FROM claims
JOIN customers USING (customer_id)
LEFT JOIN decisions USING (claim_id)
LEFT JOIN payments USING (claim_id)
"""
POOL_SIZE = 4

metadata = MetaData()

settings = Table(
    "settings",
    metadata,
    Column("payout_approval_limit", Float, nullable=False),
)
documents = Table(
    "documents",
    metadata,
    Column("name", String, primary_key=True),
    Column("position", Integer, nullable=False),
    Column("title", String, nullable=False),
    Column("text", String, nullable=False),
)
handlers = Table(
    "handlers",
    metadata,
    Column("handler_id", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("role", String, nullable=False),
    Column("can_approve_over_limit", Integer, nullable=False),
)
customers = Table(
    "customers",
    metadata,
    Column("customer_id", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("record", String, nullable=False),
)
policies = Table(
    "policies",
    metadata,
    Column("policy_id", String, primary_key=True),
    Column("record", String, nullable=False),
)
claims = Table(
    "claims",
    metadata,
    Column("claim_id", String, primary_key=True),
    Column("customer_id", String, ForeignKey("customers.customer_id"), nullable=False),
    Column("record", String, nullable=False),
    Column("status", String, nullable=False),
    Column("thread_id", String),
    Column("attempts", Integer, nullable=False),
    Column("signed_off_by", String),
    Column("signed_off_at", String),
    Column("evaluation_run_id", String, ForeignKey("runs.run_id"), index=True),
)
held_out_sources = Table(
    "held_out_sources",
    metadata,
    Column("claim_id", String, primary_key=True),
    Column("record", String, nullable=False),
)
answers = Table(
    "evaluation_answers",
    metadata,
    Column("evaluation_set", String, primary_key=True),
    Column("source_id", String, primary_key=True),
    Column("decision", String, nullable=False),
    Column("payout", Float, nullable=False),
    Column("tiny", Boolean, nullable=False),
)
decisions = Table(
    "decisions",
    metadata,
    Column("claim_id", String, ForeignKey("claims.claim_id"), primary_key=True),
    Column("decision", String, nullable=False),
    Column("payout", Float, nullable=False),
    Column("section", String, nullable=False),
    Column("reason", String, nullable=False),
    Column("decided_at", String, nullable=False),
)
payments = Table(
    "payments",
    metadata,
    Column("claim_id", String, ForeignKey("claims.claim_id"), primary_key=True),
    Column("amount", Float, nullable=False),
    Column("paid_at", String, nullable=False),
    Column("signed_off_by", String),
    Column("signed_off_at", String),
)
steps = Table(
    "steps",
    metadata,
    Column("step_id", Integer, primary_key=True, autoincrement=True),
    Column("claim_id", String, ForeignKey("claims.claim_id"), nullable=False),
    Column("thread_id", String, nullable=False),
    Column("kind", String, nullable=False),
    Column("content", String, nullable=False),
    Column("created_at", String, nullable=False),
)
runs = Table(
    "runs",
    metadata,
    Column("run_id", String, primary_key=True),
    Column("concurrency", Integer, nullable=False),
    Column("evaluation_set", String),
    Column("tiny", Boolean, nullable=False),
    Column("model", String, nullable=False),
    Column("reasoning_effort", String),
    Column("status", String, nullable=False),
    Column("started_at", String, nullable=False),
    Column("finished_at", String),
)
run_claims = Table(
    "run_claims",
    metadata,
    Column("run_id", String, ForeignKey("runs.run_id"), primary_key=True),
    Column("claim_id", String, ForeignKey("claims.claim_id"), primary_key=True),
    Column("source_id", String),
    Column("position", Integer, nullable=False),
    Column("snapshot", String),
)

model_usage = Table(
    "model_usage",
    metadata,
    Column("claim_id", String, ForeignKey("claims.claim_id"), primary_key=True),
    Column("response_id", String, primary_key=True),
    Column("segment_id", String, nullable=False),
    Column("run_id", String, ForeignKey("runs.run_id"), index=True),
    Column("thread_id", String, nullable=False),
    Column("attempt", Integer, nullable=False),
    Column("model", String, nullable=False),
    Column("input_tokens", Integer),
    Column("cached_input_tokens", Integer),
    Column("cache_write_tokens", Integer),
    Column("output_tokens", Integer),
    Column("cost", Float),
)
work_time = Table(
    "work_time",
    metadata,
    Column("claim_id", String, ForeignKey("claims.claim_id"), primary_key=True),
    Column("segment_id", String, primary_key=True),
    Column("run_id", String, ForeignKey("runs.run_id"), index=True),
    Column("thread_id", String, nullable=False),
    Column("attempt", Integer, nullable=False),
    Column("seconds", Float, nullable=False),
)

claim_view = Table(
    "claim_view",
    MetaData(),  # a view, built by seed(): create_all never creates it
    Column("claim_id", String, primary_key=True),
    Column("record", String),
    Column("status", String),
    Column("thread_id", String),
    Column("attempts", Integer),
    Column("signed_off_by", String),
    Column("signed_off_at", String),
    Column("evaluation_run_id", String),
    Column("customer_name", String),
    Column("decision", String),
    Column("payout", Float),
    Column("section", String),
    Column("reason", String),
    Column("decided_at", String),
    Column("amount", Float),
    Column("paid_at", String),
    Column("paid_signed_off_by", String),
    Column("paid_signed_off_at", String),
)

_ENGINES: dict[str, Engine] = {}


def database_path() -> Path:
    """Return the database file from UNDERCOVER_DB, or undercover.db at the root."""
    return Path(os.getenv("UNDERCOVER_DB", str(ROOT / "undercover.db")))


def build(url: str) -> Engine:
    """Build the engine for one database url, on Postgres or SQLite."""
    if url.startswith(("postgresql://", "postgres://")):
        url = "postgresql+psycopg://" + url.split("://", 1)[1]
        return create_engine(
            url,
            pool_size=POOL_SIZE,
            max_overflow=0,
            connect_args={
                "options": f"-c search_path={SCHEMA}",
                # the session pooler supports no prepared statements
                "prepare_threshold": 0,
            },
        )
    return create_engine(url, connect_args={"check_same_thread": False})


def engine() -> Engine:
    """Return the engine on the database: Supabase when DATABASE_URL is in the
    environment, else the SQLite file."""
    url = os.getenv("DATABASE_URL") or f"sqlite:///{database_path()}"
    if url not in _ENGINES:
        _ENGINES[url] = build(url)
    return _ENGINES[url]


def dispose() -> None:
    """Close every engine the process holds."""
    for db in _ENGINES.values():
        db.dispose()
    _ENGINES.clear()


def load(name: str) -> Any:
    """Read one of the JSON files in data/."""
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def seed_evaluation_sets(connection: Connection) -> None:
    """Load private evaluation sources and their handler labels."""
    connection.execute(
        held_out_sources.insert(),
        [
            {"claim_id": row["claim_id"], "record": json.dumps(row)}
            for row in load("evals/held_out_claims.json")
        ],
    )
    for evaluation_set, filename in (
        ("evaluation", "decisions.json"),
        ("held_out", "held_out_decisions.json"),
    ):
        connection.execute(
            answers.insert(),
            [
                {
                    "evaluation_set": evaluation_set,
                    "source_id": row["claim_id"],
                    "decision": row["decision"],
                    "payout": row["payout"],
                    "tiny": row["tiny"],
                }
                for row in load(f"evals/{filename}")
            ],
        )


def seed(target: Path | Engine) -> dict[str, int]:
    """Build a fresh database from data/ and count what it holds.

    Args:
        target: The SQLite file to build, or an engine to build on, which is the
            one on Supabase when DATABASE_URL is in the environment
    """
    company = load("company.json")
    handler_rows = load("handlers.json")
    customer_rows = load("customers.json")
    policy_rows = load("policies.json")
    claims_rows = load("claims.json")
    db = create_engine(f"sqlite:///{target}") if isinstance(target, Path) else target

    if db.dialect.name == "postgresql":
        with db.connect() as connection:
            connection.execute(text(SCHEMA_DDL))
            connection.commit()
    with db.connect() as connection:
        connection.execute(text("DROP VIEW IF EXISTS claim_view"))
        connection.execute(text("DROP TABLE IF EXISTS todos"))
        for checkpoint_table in (
            "checkpoint_writes",
            "checkpoint_blobs",
            "checkpoints",
        ):
            connection.execute(text(f"DROP TABLE IF EXISTS {checkpoint_table}"))  # noqa: S608
        connection.execute(text("DROP TABLE IF EXISTS checkpoint_migrations"))
        connection.commit()
    metadata.drop_all(db)
    metadata.create_all(db)
    with db.begin() as connection:
        connection.execute(
            documents.insert(),
            [
                {
                    "name": name,
                    "position": position,
                    "title": title,
                    "text": (DATA / f"{name}.md").read_text(encoding="utf-8"),
                }
                for position, (name, title) in enumerate(DOCUMENTS.items())
            ],
        )
        connection.execute(
            settings.insert(),
            {"payout_approval_limit": company["payout_approval_limit"]},
        )
        connection.execute(
            handlers.insert(),
            [
                {
                    "handler_id": h["handler_id"],
                    "name": h["name"],
                    "role": h["role"],
                    "can_approve_over_limit": h["can_approve_over_limit"],
                }
                for h in handler_rows
            ],
        )
        connection.execute(
            customers.insert(),
            [
                {
                    "customer_id": c["customer_id"],
                    "name": c["name"],
                    "record": json.dumps(c),
                }
                for c in customer_rows
            ],
        )
        connection.execute(
            policies.insert(),
            [
                {"policy_id": p["policy_id"], "record": json.dumps(p)}
                for p in policy_rows
            ],
        )
        connection.execute(
            claims.insert(),
            [
                {
                    "claim_id": c["claim_id"],
                    "customer_id": c["customer_id"],
                    "record": json.dumps(c),
                    "status": "waiting",
                    "thread_id": None,
                    "attempts": 0,
                }
                for c in claims_rows
            ],
        )
        seed_evaluation_sets(connection)
        connection.execute(text(CLAIM_VIEW_DDL))

    if isinstance(target, Path):
        db.dispose()
    return {
        "claims": len(claims_rows),
        "policies": len(policy_rows),
        "customers": len(customer_rows),
        "handlers": len(handler_rows),
    }


def prepare(db: Engine) -> None:
    """Create the database's tables on startup, seeding an empty database."""
    if db.dialect.name == "postgresql":
        with db.connect() as connection:
            connection.execute(text(SCHEMA_DDL))
            connection.commit()
    metadata.create_all(db)
    with db.connect() as connection:
        count = connection.execute(
            select(func.count()).select_from(claims)
        ).scalar_one()
    if count == 0:
        seed(db)


@contextmanager
def transaction() -> Iterator[Connection]:
    """Commit a request's database work before returning its connection."""
    with engine().begin() as connection:
        yield connection


async def database(request: Request) -> AsyncIterator[Connection]:
    """Wait for a connection without occupying a synchronous request worker."""
    slots: Semaphore | None = getattr(request.app.state, "database_slots", None)
    if slots is None:
        async with contextmanager_in_threadpool(transaction()) as connection:
            yield connection
        return
    async with slots, contextmanager_in_threadpool(transaction()) as connection:
        yield connection


Database = Annotated[Connection, Depends(database, scope="function")]
