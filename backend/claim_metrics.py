"""Persist usage and active work time for a claim."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import Connection, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from backend.database import claims, database, model_usage, run_claims, work_time
from backend.models import ClaimWorkTime, ModelUsage

router = APIRouter(prefix="/api/claims")
Database = Annotated[Connection, Depends(database, scope="function")]


def require_identity(db: Connection, claim_id: str, run_id: str | None) -> None:
    """Check claim and run references on both supported database engines."""
    if (
        db.scalar(select(claims.c.claim_id).where(claims.c.claim_id == claim_id))
        is None
    ):
        raise HTTPException(404, f"Claim {claim_id} not found")
    if (
        run_id is not None
        and db.scalar(
            select(run_claims.c.claim_id).where(
                run_claims.c.run_id == run_id, run_claims.c.claim_id == claim_id
            )
        )
        is None
    ):
        raise HTTPException(404, f"Claim {claim_id} does not belong to run {run_id}")


@router.put("/{claim_id}/model-usage", operation_id="record_model_usage")
def record_model_usage(claim_id: str, request: ModelUsage, db: Database) -> ModelUsage:
    """Record the usage of one distinct model response."""
    require_identity(db, claim_id, request.run_id)
    insert = pg_insert if db.dialect.name == "postgresql" else sqlite_insert
    db.execute(
        insert(model_usage)
        .values(claim_id=claim_id, **request.model_dump())
        .on_conflict_do_nothing(index_elements=["claim_id", "response_id"])
    )
    return request


@router.put("/{claim_id}/work-time", operation_id="record_work_time")
def record_work_time(
    claim_id: str, request: ClaimWorkTime, db: Database
) -> ClaimWorkTime:
    """Record the elapsed active time of a claim's current work segment."""
    require_identity(db, claim_id, request.run_id)
    insert = pg_insert if db.dialect.name == "postgresql" else sqlite_insert
    maximum = func.greatest if db.dialect.name == "postgresql" else func.max
    db.execute(
        insert(work_time)
        .values(claim_id=claim_id, **request.model_dump())
        .on_conflict_do_update(
            index_elements=["claim_id", "segment_id"],
            set_={"seconds": maximum(work_time.c.seconds, request.seconds)},
        )
    )
    return request
