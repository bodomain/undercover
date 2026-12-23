"""Store dispatch membership and report outcomes from the claims records."""

import json
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import Connection, RowMapping, and_, insert, or_, select, update

from backend.database import (
    claim_view,
    database,
    model_usage,
    run_claims,
    runs,
    work_time,
)
from backend.models import FinishRequest, Run, RunClaim, RunRequest

router = APIRouter(prefix="/api/runs")
Database = Annotated[Connection, Depends(database, scope="function")]


def queue_claims(db: Connection) -> list[str]:
    """Select waiting claims and recoverable work in submission order."""
    rows = db.execute(
        select(claim_view.c.claim_id, claim_view.c.record).where(
            or_(
                claim_view.c.status.in_(("waiting", "in_progress")),
                and_(
                    claim_view.c.status == "decided",
                    claim_view.c.decision == "approve",
                    claim_view.c.paid_at.is_(None),
                ),
            )
        )
    )
    ordered = sorted(
        ((json.loads(record)["submitted_on"], claim_id) for claim_id, record in rows)
    )
    return [claim_id for _, claim_id in ordered]


def get_run_row(db: Connection, run_id: str) -> RowMapping:
    """Load a run's stored settings and lifecycle state."""
    row = (
        db.execute(select(runs).where(runs.c.run_id == run_id)).mappings().one_or_none()
    )
    if row is None:
        raise HTTPException(404, f"Run {run_id} not found")
    return row


def measured(
    db: Connection, table: Any, column: Any, run_id: str
) -> dict[str, list[float | None]]:
    """Read each claim's recorded values for this run."""
    values: dict[str, list[float | None]] = {}
    for claim_id, value in db.execute(
        select(table.c.claim_id, column).where(table.c.run_id == run_id)
    ):
        values.setdefault(claim_id, []).append(value)
    return values


def total_cost(costs: list[float | None]) -> float | None:
    """Leave a total unavailable when any of its costs is unavailable."""
    if None in costs:
        return None
    return sum(cost for cost in costs if cost is not None)


def run_claim_results(db: Connection, run_id: str) -> list[RunClaim]:
    """Build the latest outcomes or read the snapshots for an ended run."""
    costs = measured(db, model_usage, model_usage.c.cost, run_id)
    durations = measured(db, work_time, work_time.c.seconds, run_id)
    rows = db.execute(
        select(
            run_claims.c.claim_id,
            run_claims.c.snapshot,
            claim_view.c.status,
            claim_view.c.decision,
            claim_view.c.payout,
            claim_view.c.reason,
            claim_view.c.paid_at,
        )
        .join(claim_view, claim_view.c.claim_id == run_claims.c.claim_id)
        .where(run_claims.c.run_id == run_id)
        .order_by(run_claims.c.position)
    ).mappings()
    return [
        RunClaim.model_validate_json(row["snapshot"])
        if row["snapshot"] is not None
        else RunClaim(
            claim_id=row["claim_id"],
            status=row["status"],
            decision=row["decision"],
            payout=row["payout"],
            reason=row["reason"],
            payment_due=row["decision"] == "approve" and row["paid_at"] is None,
            model_cost=total_cost(costs.get(row["claim_id"], [])),
            active_seconds=sum(
                seconds or 0 for seconds in durations.get(row["claim_id"], [])
            ),
        )
        for row in rows
    ]


def dispatch_summary(claims: list[RunClaim]) -> str:
    """Summarize decisions and show which claims need more work."""
    approved, declined, referred = (
        sum(claim.decision == decision for claim in claims)
        for decision in ("approve", "decline", "refer")
    )
    lines = [f"{approved} approved, {declined} declined, {referred} referred."]
    for claim in claims:
        if claim.status == "waiting_for_sign_off":
            lines.append(
                f"{claim.claim_id} waiting for sign-off on ${claim.payout:,.2f}."
            )
        elif claim.status == "decided" and claim.payment_due:
            lines.append(f"{claim.claim_id} still needs payment.")
        elif claim.status == "left_for_handler":
            lines.append(f"{claim.claim_id} left for a handler.")
        elif claim.status in ("in_progress", "waiting"):
            label = claim.status.replace("_", " ")
            lines.append(f"{claim.claim_id} still {label}.")
    return "\n".join(lines)


def run_result(db: Connection, row: RowMapping) -> Run:
    """Read a run and aggregate only the work attributed to it."""
    claims = run_claim_results(db, row["run_id"])
    finished = (
        datetime.fromisoformat(row["finished_at"])
        if row["finished_at"]
        else datetime.now(UTC)
    )
    return Run(
        **row,
        claims=claims,
        seconds=(finished - datetime.fromisoformat(row["started_at"])).total_seconds(),
        model_cost=total_cost([claim.model_cost for claim in claims]),
        active_seconds=sum(claim.active_seconds for claim in claims),
        summary=dispatch_summary(claims) if row["finished_at"] else None,
    )


@router.post("", operation_id="start_run")
def start_run(request: RunRequest, db: Database) -> Run:
    """Create a run and save its ordered claim membership."""
    if request.evaluation_set is not None:
        raise HTTPException(422, "Evaluations are unavailable")
    run_id = str(uuid.uuid4())
    db.execute(
        insert(runs).values(
            run_id=run_id,
            status="running",
            started_at=datetime.now(UTC).isoformat(),
            **request.model_dump(),
        )
    )
    ids = queue_claims(db)
    if ids:
        db.execute(
            insert(run_claims),
            [
                {"run_id": run_id, "claim_id": claim_id, "position": position}
                for position, claim_id in enumerate(ids)
            ],
        )
    return run_result(db, get_run_row(db, run_id))


@router.get("/latest", operation_id="get_latest_run")
def get_latest_run(db: Database) -> Run | None:
    """Return the newest dispatch with its claims and totals."""
    row = (
        db.execute(
            select(runs)
            .where(runs.c.evaluation_set.is_(None))
            .order_by(runs.c.started_at.desc(), runs.c.run_id.desc())
            .limit(1)
        )
        .mappings()
        .one_or_none()
    )
    return run_result(db, row) if row is not None else None


@router.get("/{run_id}/claims", operation_id="list_run_claims")
def list_run_claims(run_id: str, db: Database) -> list[str]:
    """Return the ordered claim IDs assigned to a run."""
    get_run_row(db, run_id)
    return list(
        db.scalars(
            select(run_claims.c.claim_id)
            .where(run_claims.c.run_id == run_id)
            .order_by(run_claims.c.position)
        )
    )


def settle(db: Connection, run_id: str, status: Literal["finished", "stopped"]) -> None:
    """Set a final status and freeze the run's outcomes together."""
    get_run_row(db, run_id)
    changed = db.execute(
        update(runs)
        .where(runs.c.run_id == run_id, runs.c.status == "running")
        .values(status=status, finished_at=datetime.now(UTC).isoformat())
    )
    if changed.rowcount != 1:
        raise HTTPException(409, f"Run {run_id} has finished")
    for result in run_claim_results(db, run_id):
        db.execute(
            update(run_claims)
            .where(
                run_claims.c.run_id == run_id, run_claims.c.claim_id == result.claim_id
            )
            .values(snapshot=result.model_dump_json())
        )


@router.post("/{run_id}/finish", operation_id="finish_run")
def finish_run(run_id: str, request: FinishRequest, db: Database) -> Run:
    """Finish a run and preserve its recorded outcomes."""
    settle(db, run_id, request.status)
    return run_result(db, get_run_row(db, run_id))


@router.post("/stop", operation_id="stop_running_runs")
def stop_running_runs(db: Database) -> list[str]:
    """Mark interrupted runs stopped and return evaluation threads for cleanup."""
    running = db.scalars(select(runs.c.run_id).where(runs.c.status == "running")).all()
    for run_id in running:
        settle(db, run_id, "stopped")
    return []
