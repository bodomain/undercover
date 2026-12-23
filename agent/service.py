"""Accept runs and resume signed-off claims in the agent process."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from threading import Lock
from time import sleep
from typing import Literal

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException
from langfuse import get_client
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from agent import api, harness
from agent.dispatcher import dispatch

log = logging.getLogger(__name__)
admission = Lock()
EvaluationSet = Literal["evaluation", "held_out"]


def clear_threads(threads: list[str]) -> None:
    """Remove spent evaluation checkpoints from the claim checkpointer."""
    if threads:
        saver = harness.checkpointer()
        for thread in threads:
            saver.delete_thread(thread)


def recover_runs() -> None:
    """Finish recovering saved runs when the backend finishes starting."""
    attempts = 20
    for attempt in range(attempts):
        try:
            clear_threads(api.stop_running_runs())
            return
        except httpx.TransportError:
            if attempt == attempts - 1:
                raise
            sleep(0.5)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Recover persisted runs at startup and release the checkpoint pool at exit."""
    await run_in_threadpool(recover_runs)
    try:
        yield
    finally:
        harness.close_checkpointers()


app = FastAPI(title="UnderCover Agent", lifespan=lifespan)


class DispatchRequest(BaseModel):
    concurrency: int = Field(strict=True, ge=1, le=25)


class EvaluationRequest(DispatchRequest):
    evaluation_set: EvaluationSet
    tiny: bool


class Report(BaseModel):
    claim_id: str
    report: str


def execute_run(
    concurrency: int, evaluation_set: EvaluationSet | None, tiny: bool
) -> None:
    """Create, work and settle one admitted run in the background."""
    run_id = None
    status: Literal["finished", "stopped"] = "stopped"
    try:
        llm = harness.model()
        model, effort = harness.model_settings()
        run_id = api.start_run(concurrency, evaluation_set, tiny, model, effort)[
            "run_id"
        ]
        dispatch(run_id, concurrency, partial(harness.work_run_claim, llm=llm))
        status = "finished"
    except Exception:
        log.exception("Run %s stopped", run_id)
    finally:
        try:
            if run_id is not None:
                api.finish_run(run_id, status)
                if evaluation_set is not None:
                    clear_threads(api.list_evaluation_threads(run_id))
        finally:
            admission.release()
        get_client().flush()


def accept(
    background: BackgroundTasks,
    concurrency: int,
    evaluation_set: EvaluationSet | None,
    tiny: bool,
) -> dict[str, str]:
    """Reserve the one active slot before scheduling a run."""
    if not admission.acquire(blocking=False):
        raise HTTPException(409, "A dispatch or evaluation is already running.")
    background.add_task(execute_run, concurrency, evaluation_set, tiny)
    return {"status": "accepted"}


@app.post("/api/dispatches", operation_id="start_dispatch", status_code=202)
def start_dispatch(
    request: DispatchRequest, background: BackgroundTasks
) -> dict[str, str]:
    """Accept a dispatch and work it in the background."""
    return accept(background, request.concurrency, None, False)


@app.post("/api/evaluations", operation_id="start_evaluation", status_code=202)
def start_evaluation(
    request: EvaluationRequest, background: BackgroundTasks
) -> dict[str, str]:
    """Accept an evaluation and work its copies in the background."""
    return accept(background, request.concurrency, request.evaluation_set, request.tiny)


@app.post("/api/claims/{claim_id}/signed-off", operation_id="signed_off")
def signed_off(claim_id: str) -> Report:
    """Resume the claim approved by a handler."""
    with harness.reserve_claim(claim_id, wait=True):
        claim = api.get_claim(claim_id)
        if claim["status"] == "in_progress" and claim["sign_off"] is not None:
            line = harness.carry_on(claim, harness.claim_agent(harness.model()))
        else:
            line = f"{claim_id}  {claim['status']}"
    get_client().flush()
    return Report(claim_id=claim_id, report=line)
