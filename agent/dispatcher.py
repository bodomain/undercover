"""Fan out a run's claims to bounded, independent workers."""

import logging
from collections.abc import Callable
from typing import TypedDict

from langgraph.errors import NodeError
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, RetryPolicy, Send

from agent import api
from agent.harness import TRANSIENT_ERRORS

log = logging.getLogger(__name__)


class Dispatch(TypedDict):
    run_id: str
    claims: list[str]


class WorkClaim(TypedDict):
    run_id: str
    claim_id: str


def list_claims(state: Dispatch) -> dict[str, list[str]]:
    """Read the claim IDs assigned to this run."""
    return {"claims": api.list_run_claims(state["run_id"])}


def fan_out(state: Dispatch) -> list[Send]:
    """Assign one worker invocation to each claim."""
    return [
        Send("work_claim", WorkClaim(run_id=state["run_id"], claim_id=claim_id))
        for claim_id in state["claims"]
    ]


def after_error(state: WorkClaim, error: NodeError) -> Command:
    """Isolate a failed worker and leave saved work available for recovery."""
    log.warning("Claim %s worker ended with %s", state.get("claim_id"), error.error)
    return Command()


def worker_graph(work: Callable[[str, str], None]):
    """Give each worker an isolated retry lifecycle."""

    def worker(state: WorkClaim) -> dict[str, str]:
        work(state["claim_id"], state["run_id"])
        return {}

    builder = StateGraph(WorkClaim)
    builder.add_node(
        "work_claim",
        worker,
        retry_policy=RetryPolicy(max_attempts=3, retry_on=TRANSIENT_ERRORS),
        error_handler=after_error,  # pyright: ignore[reportArgumentType]
    )
    builder.add_edge(START, "work_claim")
    builder.add_edge("work_claim", END)
    return builder.compile()


def dispatch(run_id: str, concurrency: int, work: Callable[[str, str], None]) -> None:
    """Run the claim workers and wait for them before returning."""
    retrying_worker = worker_graph(work)

    def invoke_worker(state: WorkClaim) -> dict[str, str]:
        # LangGraph 1.2.12 can re-raise handled errors from parallel sync futures.
        retrying_worker.invoke(state)
        return {}

    builder = StateGraph(Dispatch)
    builder.add_node("list_claims", list_claims)
    builder.add_node("work_claim", invoke_worker)
    builder.add_edge(START, "list_claims")
    builder.add_conditional_edges("list_claims", fan_out, ["work_claim"])
    builder.add_edge("work_claim", END)
    builder.compile().invoke(
        {"run_id": run_id, "claims": []}, {"max_concurrency": concurrency}
    )
