"""Create isolated evaluation claims and score them against backend labels."""

import json
import uuid
from collections.abc import Sequence

from sqlalchemy import Connection, insert, select

from backend.database import answers, claims, held_out_sources, run_claims
from backend.models import (
    DecisionKind,
    EvaluationScores,
    EvaluationSet,
    RunClaim,
    ScoredClaim,
)


def copy_claims(
    db: Connection, run_id: str, evaluation_set: EvaluationSet, tiny: bool
) -> list[tuple[str, str]]:
    """Copy the selected evidence into distinct claims for the new run."""
    sources = claims if evaluation_set == "evaluation" else held_out_sources
    query = (
        select(sources.c.claim_id, sources.c.record)
        .join(answers, answers.c.source_id == sources.c.claim_id)
        .where(answers.c.evaluation_set == evaluation_set)
    )
    if tiny:
        query = query.where(answers.c.tiny.is_(True))
    records = sorted(
        ((source_id, json.loads(record)) for source_id, record in db.execute(query)),
        key=lambda item: (item[1]["submitted_on"], item[0]),
    )
    copied = []
    for source_id, record in records:
        claim_id = f"EVAL-{uuid.uuid4().hex[:12]}"
        db.execute(
            insert(claims).values(
                claim_id=claim_id,
                customer_id=record["customer_id"],
                record=json.dumps(record | {"claim_id": claim_id}),
                status="waiting",
                attempts=0,
                evaluation_run_id=run_id,
            )
        )
        copied.append((claim_id, source_id))
    return copied


CENTS_PER_DOLLAR = 100


def payout_difference(payout: float, expected: float) -> int:
    """Compare payouts in cents so the one-dollar boundary is exact."""
    return abs(round(payout * CENTS_PER_DOLLAR) - round(expected * CENTS_PER_DOLLAR))


def mistake_cost(
    decision: str, payout: float, handler: str, handler_payout: float
) -> float:
    """Apply UnderCover's evaluation mistake costs."""
    if decision == handler:
        return (
            payout_difference(payout, handler_payout) / CENTS_PER_DOLLAR
            if decision == "approve"
            else 0
        )
    return {"decline": 1500, "approve": payout, "refer": 50}[decision]


def score_claims(
    db: Connection,
    run_id: str,
    evaluation_set: EvaluationSet,
    results: Sequence[RunClaim],
) -> list[ScoredClaim]:
    """Join saved claim outcomes to their evaluation labels."""
    rows = db.execute(
        select(run_claims.c.claim_id, answers.c.decision, answers.c.payout)
        .join(answers, answers.c.source_id == run_claims.c.source_id)
        .where(
            run_claims.c.run_id == run_id, answers.c.evaluation_set == evaluation_set
        )
    )
    labels = {claim_id: (decision, payout) for claim_id, decision, payout in rows}
    return [score_claim(result, *labels[result.claim_id]) for result in results]


def score_claim(
    result: RunClaim, handler: DecisionKind, expected: float
) -> ScoredClaim:
    """Score one result, treating a missing decision as a referral."""
    decision = result.decision or "refer"
    payout = result.payout or 0
    return ScoredClaim(
        claim_id=result.claim_id,
        status=result.status,
        agent_decision=decision,
        agent_payout=payout,
        reason=result.reason,
        handler_decision=handler,
        handler_payout=expected,
        correct=decision == handler
        and payout_difference(payout, expected) <= CENTS_PER_DOLLAR,
        mistake_cost=mistake_cost(decision, payout, handler, expected),
        model_cost=result.model_cost,
        active_seconds=result.active_seconds,
        decided=result.decision is not None,
    )


def scores(
    results: Sequence[ScoredClaim], model_cost: float | None, seconds: float
) -> EvaluationScores:
    """Aggregate the scoreboard's measures across selected claims."""
    count = len(results)
    if count == 0:
        return EvaluationScores(
            decision_accuracy=0,
            accuracy=0,
            cost_of_mistakes=0,
            straight_through=0,
            model_cost_per_claim=None,
            seconds_per_claim=0,
            seconds=seconds,
        )
    return EvaluationScores(
        decision_accuracy=sum(r.agent_decision == r.handler_decision for r in results)
        / count,
        accuracy=sum(r.correct for r in results) / count,
        cost_of_mistakes=sum(r.mistake_cost for r in results),
        straight_through=sum(r.agent_decision != "refer" for r in results) / count,
        model_cost_per_claim=model_cost / count if model_cost is not None else None,
        seconds_per_claim=sum(r.active_seconds for r in results) / count,
        seconds=seconds,
    )
