"""Build and run each independently checkpointed claim graph."""

import json
import logging
import os
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import Context
from threading import Condition, Lock
from typing import Annotated, Any, TypedDict, cast

from langchain.agents.middleware.model_call_limit import ModelCallLimitExceededError
from langchain.tools import ToolException
from langchain_core.exceptions import ModelRateLimitError, ModelTimeoutError
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langchain_openai import ChatOpenAI
from langfuse.langchain import CallbackHandler
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from langgraph.runtime import get_runtime
from langgraph.types import Command, interrupt
from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool
from pydantic import SecretStr

from agent import api
from agent.claim_work import ClaimWork
from agent.tools import CLAIM_TOOLS, ClaimContext
from agent.usage import LUNA, LUNA_EFFORT

log = logging.getLogger(__name__)

ClaimAgent = CompiledStateGraph[Any, ClaimContext, Any, Any]

CLAIM_MODEL_CALLS = 30
NO_DECISION = "The agent finished without recording a decision"
TRANSIENT_ERRORS = (ModelRateLimitError, ModelTimeoutError)
POOL_LIMIT = 4
_memory = InMemorySaver()
_pool: ConnectionPool[Connection[DictRow]] | None = None
_pool_lock = Lock()

_claims_available = Condition()
_active_claims: set[str] = set()


@contextmanager
def reserve_claim(claim_id: str, *, wait: bool) -> Iterator[bool]:
    """Coordinate dispatch and sign-off work for the same claim thread."""

    def available() -> bool:
        return claim_id not in _active_claims

    with _claims_available:
        if wait:
            _claims_available.wait_for(available)
        reserved = available()
        if reserved:
            _active_claims.add(claim_id)
    try:
        yield reserved
    finally:
        if reserved:
            with _claims_available:
                _active_claims.remove(claim_id)
                _claims_available.notify_all()


class ClaimState(TypedDict):
    """What the claim graph keeps for one claim, saved after every step."""

    messages: Annotated[list, add_messages]
    claim_id: str
    payout: float
    reason: str
    model_calls: int
    way: str | None


def model_settings() -> tuple[str, str | None]:
    """Return the chosen OpenAI model ID and explicit reasoning effort."""
    override = os.getenv("MODEL_NAME")
    return (override, None) if override else (LUNA, LUNA_EFFORT)


def model() -> ChatOpenAI:
    """Connect to GPT-6 Luna through the OpenAI Responses API."""
    name, effort = model_settings()
    return ChatOpenAI(
        model=name,
        base_url="https://api.openai.com/v1",
        api_key=SecretStr(os.environ["OPENAI_API_KEY"]),
        use_responses_api=True,
        reasoning={"effort": effort} if effort else None,
        timeout=120,
        max_retries=5,
    )


def refused(error: Exception) -> str:
    """Show the model why a tool was refused; let any other error stop the graph."""
    if isinstance(error, api.Refused):
        return f"Refused with status {error}"
    if isinstance(error, ToolException):
        return str(error)
    raise error


TOOL_NODE = ToolNode(CLAIM_TOOLS, handle_tool_errors=refused)


def checkpoint_pool(url: str) -> ConnectionPool[Connection[DictRow]]:
    """Open and initialize the process's bounded pool once."""
    pool = ConnectionPool[Connection[DictRow]](
        url,
        min_size=0,
        max_size=POOL_LIMIT,
        open=False,
        check=cast(
            "Callable[[Connection[DictRow]], None]", ConnectionPool.check_connection
        ),
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            "options": "-c search_path=undercover",
        },
    )
    pool.open()
    try:
        PostgresSaver(pool).setup()
    except Exception:
        pool.close()
        raise
    return pool


def checkpointer() -> BaseCheckpointSaver:
    """Give each graph a saver on the shared pool, or share local memory."""
    global _pool  # noqa: PLW0603
    url = os.getenv("DATABASE_URL")
    if not url:
        return _memory
    with _pool_lock:
        if _pool is None:
            _pool = checkpoint_pool(url)
    return PostgresSaver(_pool)


def close_checkpointers() -> None:
    """Close the process's checkpoint connections at shutdown."""
    global _pool  # noqa: PLW0603
    with _pool_lock:
        if _pool is not None:
            _pool.close()
            _pool = None


def start_state(claim_id: str) -> ClaimState:
    """The state a claim's graph starts from, with every key set."""
    return {
        "messages": [HumanMessage(f"Claim {claim_id}")],
        "claim_id": claim_id,
        "payout": 0.0,
        "reason": "",
        "model_calls": 0,
        "way": None,
    }


def trace(claim_id: str, thread_id: str, run_id: str | None = None) -> RunnableConfig:
    """Trace a claim's work to one Langfuse session, named after the claim and its
    thread, when the Langfuse keys are in the environment."""
    if not os.getenv("LANGFUSE_PUBLIC_KEY"):
        return {}
    metadata: dict[str, Any] = {"langfuse_session_id": f"{claim_id} {thread_id}"}
    if run_id is not None:
        metadata["langfuse_tags"] = [run_id]
    return {"callbacks": [CallbackHandler()], "metadata": metadata}


def thread_config(
    claim_id: str, thread_id: str, run_id: str | None = None
) -> RunnableConfig:
    """The config a claim's graph runs under: its thread, traced to one session."""
    config: RunnableConfig = {"configurable": {"thread_id": thread_id}}
    return config | trace(claim_id, thread_id, run_id)


def describe(error: Exception) -> str:
    """Say in one line what went wrong."""
    lines = str(error).splitlines()
    return f"{type(error).__name__}: {lines[0]}" if lines else type(error).__name__


def report(claim: dict[str, Any], reason: str) -> str:
    """Say in one line how a claim ended: its decision and payout, or why it failed."""
    claim_id, status, decision = claim["claim_id"], claim["status"], claim["decision"]
    if status == "waiting":
        return f"{claim_id}  failed: {reason}, back in the queue"
    if status == "left_for_handler":
        return f"{claim_id}  failed: {reason}, left for a handler"
    line = f"{claim_id}  {decision['decision']}  ${decision['payout']:,.2f}"
    if status == "waiting_for_sign_off":
        return f"{line}, waiting for sign-off"
    if decision["decision"] == "approve" and claim["payment"] is None:
        return f"{line}, not paid"
    return line


def finish(claim_id: str, reason: str) -> str:
    """Fail a claim still in progress, and say in one line how it ended."""
    claim = api.get_claim(claim_id)
    if claim["status"] == "in_progress" and claim["decision"] is None:
        claim = api.fail_claim(claim_id, reason)
    line = report(claim, reason)
    log.info(line)
    return line


def call_model(llm: BaseChatModel, system: SystemMessage):
    """Make the graph's model node: call the model with the claim's conversation."""
    model_with_tools = llm.bind_tools(CLAIM_TOOLS)

    def agent(state: ClaimState, config: RunnableConfig) -> dict[str, Any]:
        """Call the model, recording its reply and at most the limit of calls."""
        calls = state["model_calls"] + 1
        if calls > CLAIM_MODEL_CALLS:
            raise ModelCallLimitExceededError(calls, calls, None, CLAIM_MODEL_CALLS)
        reply = model_with_tools.invoke([system, *state["messages"]], config=config)
        if work := get_runtime(ClaimContext).context.work:
            name = getattr(llm, "model_name", LUNA)
            work.record_model(cast(AIMessage, reply), name)
        if reply.text:
            api.record_step(state["claim_id"], "message", reply.text)
        for tool_call in reply.tool_calls:
            args = ", ".join(
                f"{key}={json.dumps(value)}" for key, value in tool_call["args"].items()
            )
            api.record_step(
                state["claim_id"], "tool_call", f"{tool_call['name']}({args})"
            )
        return {"messages": [reply], "model_calls": calls}

    return agent


def run_tools(state: ClaimState, config: RunnableConfig) -> dict[str, Any]:
    """Run the tools the model asked for, recording what each returned."""
    runtime = get_runtime(ClaimContext)
    result = TOOL_NODE.invoke(state, config, runtime=runtime)
    for message in result["messages"]:
        api.record_step(
            state["claim_id"], "tool_result", f"{message.name}: {message.text}"
        )
        if message.artifact:
            api.record_step(state["claim_id"], *message.artifact)
    if work := runtime.context.work:
        work.record_time()
    return result


def route(state: ClaimState) -> dict[str, Any]:
    """Read the claim's record back, ready to pay an approval."""
    claim = api.get_claim(state["claim_id"])
    decision = claim["decision"]
    way = None
    if decision and decision["decision"] == "approve" and claim["payment"] is None:
        way = "approval" if claim["status"] == "waiting_for_sign_off" else "pay"
    payout = decision["payout"] if decision else 0.0
    reason = decision["reason"] if decision else ""
    return {"payout": payout, "reason": reason, "way": way}


def approval(state: ClaimState) -> dict[str, Any]:
    """Wait for a handler to sign off a payout over the limit."""
    interrupt(
        {
            "claim_id": state["claim_id"],
            "payout": state["payout"],
            "reason": state["reason"],
        }
    )
    return {}


def pay(state: ClaimState) -> dict[str, Any]:
    """Pay the claim, unless it has been paid already."""
    api.pay_claim(state["claim_id"], state["payout"])
    return {}


def after_agent(state: ClaimState) -> str:
    """Run the tools the model asked for, or move on to the claim's record."""
    return "tools" if state["messages"][-1].tool_calls else "route"


def after_route(state: ClaimState) -> Any:
    """Follow the way the claim's record points: approval, payment or done."""
    return state["way"] or END


def claim_agent(
    llm: BaseChatModel, saver: BaseCheckpointSaver | None = None
) -> ClaimAgent:
    """Build the claim agent: a graph that saves its progress after every step,
    pays an approval as its last step, and waits when the backend holds a payout.
    The checkpointer is the process's own, or the one given, as the agent's
    service gives each request a connection of its own."""
    agent = call_model(llm, SystemMessage(api.get_instructions()["claim"]))
    builder = StateGraph(ClaimState, context_schema=ClaimContext)
    builder.add_node("agent", agent)
    builder.add_node("tools", run_tools)
    builder.add_node("route", route)
    builder.add_node("approval", approval)
    builder.add_node("pay", pay)
    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", after_agent, ["tools", "route"])
    builder.add_edge("tools", "agent")
    builder.add_conditional_edges("route", after_route, ["approval", "pay", END])
    builder.add_edge("approval", "pay")
    builder.add_edge("pay", END)
    return builder.compile(checkpointer=saver or checkpointer())


def run_graph(
    agent: ClaimAgent, input: Any, work: ClaimWork, config: RunnableConfig
) -> Any:
    """Invoke and time one independently traced claim graph."""
    work.record_time()
    try:
        result = Context().run(
            agent.invoke,
            input,
            config,
            durability="sync",
            context=ClaimContext(work.claim_id, work),
        )
    except Exception:
        try:
            work.record_time()
        except Exception:
            log.exception("Could not record work time for %s", work.claim_id)
        raise
    work.record_time()
    return result


def approval_due(claim: dict[str, Any]) -> bool:
    """Recognize a recorded approval that can be paid now."""
    decision = claim["decision"]
    return bool(
        decision
        and decision["decision"] == "approve"
        and claim["payment"] is None
        and claim["status"] in ("decided", "in_progress")
    )


def invoke_attempt(
    agent: ClaimAgent, graph_input: Any, work: ClaimWork, config: RunnableConfig
) -> str:
    """Drive the graph without spending another claim attempt on a model wait."""
    reason = NO_DECISION
    try:
        run_graph(agent, graph_input, work, config)
    except TRANSIENT_ERRORS:
        if work.run_id is not None:
            raise
        reason = "The model is temporarily unavailable"
        claim = api.get_claim(work.claim_id)
        if claim["status"] == "in_progress":
            return f"{work.claim_id}  in progress: {reason}"
    except Exception as error:
        reason = describe(error)
    return finish(work.claim_id, reason)


def work_claim(claim_id: str, agent: ClaimAgent, run_id: str | None = None) -> str:
    """Work one claim, carrying on an interrupted one, and report how it ended."""
    claim = api.get_claim(claim_id)
    if claim["evaluation_copy"] and run_id is None:
        raise api.Refused("403: Evaluation claims belong to their evaluation")
    if claim["status"] == "in_progress" or approval_due(claim):
        return carry_on(claim, agent, run_id)
    thread_id = str(uuid.uuid4())
    claim = api.start_claim(claim_id, thread_id)
    work = ClaimWork(claim_id, run_id, thread_id, claim["attempts"])
    return invoke_attempt(
        agent, start_state(claim_id), work, thread_config(claim_id, thread_id, run_id)
    )


def carry_on(
    claim: dict[str, Any], agent: ClaimAgent, run_id: str | None = None
) -> str:
    """Continue an existing attempt from its last checkpoint."""
    claim_id, thread_id = claim["claim_id"], claim["thread_id"]
    config = thread_config(claim_id, thread_id, run_id)
    state = agent.get_state(config)
    work = ClaimWork(claim_id, run_id, thread_id, claim["attempts"])
    if state.next == ("approval",):
        graph_input = Command(resume=claim["sign_off"])
    elif approval_due(claim):
        api.pay_claim(claim_id, claim["decision"]["payout"])
        work.record_time()
        return finish(claim_id, NO_DECISION)
    elif state.next:
        graph_input = None
    elif not state.values:
        graph_input = start_state(claim_id)
    else:
        return finish(claim_id, NO_DECISION)
    return invoke_attempt(agent, graph_input, work, config)


def work_run_claim(claim_id: str, run_id: str, llm: BaseChatModel) -> None:
    """Work one dispatch member and retry once if the attempt returned to waiting."""
    with reserve_claim(claim_id, wait=False) as reserved:
        if reserved:
            work_run_attempts(claim_id, run_id, llm)


def work_run_attempts(claim_id: str, run_id: str, llm: BaseChatModel) -> None:
    """Work a reserved claim and retry an ordinary failed attempt."""
    agent = claim_agent(llm)
    before = api.get_claim(claim_id)
    if before["status"] not in ("waiting", "in_progress") and not approval_due(before):
        return
    work_claim(claim_id, agent, run_id)
    if api.get_claim(claim_id)["status"] == "waiting":
        work_claim(claim_id, agent, run_id)
