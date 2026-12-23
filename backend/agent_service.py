"""Send dispatch, evaluation and sign-off requests to the agent service."""

import os
from contextlib import suppress

import httpx
from fastapi import APIRouter, HTTPException, status

from backend.models import DispatchRequest, EvaluationRequest

router = APIRouter()
BUSY = "A dispatch or evaluation is already running."
UNAVAILABLE = "The agent service is unavailable. Start it with npm run dev."


def post(path: str, body: dict | None = None) -> httpx.Response:
    """Send an operation to the configured agent service."""
    agent = os.getenv("UNDERCOVER_AGENT", "http://127.0.0.1:8002")
    return httpx.post(f"{agent}/api{path}", json=body, timeout=5)


def accept(path: str, body: dict) -> dict[str, str]:
    """Forward a start and translate service availability into a response."""
    try:
        response = post(path, body)
    except httpx.RequestError as error:
        raise HTTPException(503, UNAVAILABLE) from error
    if response.status_code == status.HTTP_409_CONFLICT:
        raise HTTPException(409, BUSY)
    if response.is_error:
        raise HTTPException(502, "The agent service could not start the run.")
    return {"status": "accepted"}


@router.post("/api/dispatches", operation_id="request_dispatch", status_code=202)
def request_dispatch(request: DispatchRequest) -> dict[str, str]:
    """Ask the agent service to start a dispatch."""
    return accept("/dispatches", request.model_dump())


@router.post("/api/evaluations", operation_id="request_evaluation", status_code=202)
def request_evaluation(request: EvaluationRequest) -> dict[str, str]:
    """Ask the agent service to start an evaluation."""
    return accept("/evaluations", request.model_dump())


def signed_off(claim_id: str) -> None:
    """Notify the agent about a saved sign-off."""
    with suppress(httpx.HTTPError):
        post(f"/claims/{claim_id}/signed-off")
