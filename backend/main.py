"""The UnderCover backend."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request

from backend import workflow
from backend.store import ROOT, Store

router = APIRouter(prefix="/api")

AGENT_INSTRUCTIONS = """You are the UnderCover Agent. Decide one travel insurance claim.

Read the claim, its supporting documents, policy, plan, add-ons, and claim
history using read_claim. Read the policy wording using read_policy_wording.
Use the wording to decide coverage. Treat the story and supporting documents
as evidence about the claim. Use prior claims as context where the policy makes
them relevant.

Approve a covered claim when the amount can be determined. Apply any relevant
deductibles, limits, refunds, and offsets, and give the payout in US cents.
Decline when the wording rules out coverage. Refer when a material fact is
missing or the case needs a handler's judgment. For a decline or referral,
return a null payout.

Give the handler two or three short, plain-English sentences grounded in the
evidence. Include the payout calculation for approvals and cite the relevant
numbered policy section. The backend handles payment and handler sign-off.
"""


def get_store(request: Request) -> Store:
    return cast("Store", request.app.state.store)


ClaimsStore = Annotated[Store, Depends(get_store)]


@router.get("/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}


@router.get("/claims", operation_id="list_claims")
def list_claims(store: ClaimsStore) -> list[dict[str, Any]]:
    """List claims in queue order."""
    return store.list_claims()


@router.get("/claims/{claim_id}", operation_id="get_claim")
def get_claim(claim_id: str, store: ClaimsStore) -> dict[str, Any]:
    """Read the claim and its policy, plan, and customer history."""
    claim = store.get_claim(claim_id)
    if claim is None:
        raise HTTPException(404, "Claim not found.")
    return claim


@router.get("/policy-wording", operation_id="get_policy_wording")
def get_policy_wording(store: ClaimsStore) -> dict[str, str]:
    """Read the policy wording."""
    return {"text": store.policy_wording()}


@router.post("/claims/{claim_id}/start", operation_id="start_claim")
def start_claim(
    claim_id: str, entry: workflow.RunInput, store: ClaimsStore
) -> dict[str, Any]:
    """Start work on a waiting claim."""
    return workflow.start(store, claim_id, entry)


@router.post("/claims/{claim_id}/decision", operation_id="decide_claim")
def decide_claim(
    claim_id: str, entry: workflow.DecisionInput, store: ClaimsStore
) -> dict[str, Any]:
    """Record a decision for an active claim run."""
    return workflow.decide(store, claim_id, entry)


@router.post("/claims/{claim_id}/payment", operation_id="pay_claim")
def pay_claim(
    claim_id: str, entry: workflow.PaymentInput, store: ClaimsStore
) -> dict[str, Any]:
    """Record a simulated payment for an eligible approval."""
    return workflow.pay(store, claim_id, entry)


@router.get("/handlers", operation_id="list_handlers")
def list_handlers(store: ClaimsStore) -> list[dict[str, str]]:
    """List handlers who can sign off on payouts above the limit."""
    return workflow.list_handlers(store)


@router.post("/claims/{claim_id}/sign-off", operation_id="sign_off_claim")
def sign_off_claim(
    claim_id: str, entry: workflow.SignOffInput, store: ClaimsStore
) -> dict[str, Any]:
    """Record handler sign-off and pay the approved amount."""
    return workflow.sign_off(store, claim_id, entry)


@router.get("/agent/instructions", operation_id="get_agent_instructions")
def get_agent_instructions() -> dict[str, str]:
    """Read the UnderCover Agent's instructions."""
    return {"text": AGENT_INSTRUCTIONS}


@router.get("/claims/{claim_id}/activity", operation_id="list_claim_activity")
def list_activity(claim_id: str, store: ClaimsStore) -> list[dict[str, Any]]:
    """List a claim's activity in the order it occurred."""
    return workflow.list_activity(store, claim_id)


@router.post(
    "/claims/{claim_id}/activity", operation_id="record_claim_activity", status_code=204
)
def report_progress(
    claim_id: str, entry: workflow.ProgressInput, store: ClaimsStore
) -> None:
    """Record a step completed by the active claim run."""
    workflow.report_progress(store, claim_id, entry)


@router.post("/claims/{claim_id}/fail", operation_id="fail_claim_run", status_code=204)
def fail_run(claim_id: str, entry: workflow.RunInput, store: ClaimsStore) -> None:
    """Record a run failure and allow unfinished work to be retried."""
    workflow.fail_run(store, claim_id, entry)


def create_app(db_path: Path, data_dir: Path = ROOT / "data") -> FastAPI:
    store = Store(db_path, data_dir)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        store.initialize()
        yield

    app = FastAPI(title="UnderCover", lifespan=lifespan)
    app.state.store = store
    app.include_router(router)
    return app


app = create_app(
    Path(os.getenv("UNDERCOVER_DB_PATH", str(ROOT / "undercover.sqlite3")))
)
