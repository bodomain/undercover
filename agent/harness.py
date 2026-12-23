"""The harness: a queue agent works the run, and a claim agent, a LangGraph graph,
works each claim and saves its progress after every step."""

import json
import logging
import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import Context
from functools import partial
from typing import Annotated, Any, TypedDict, cast

import psycopg
from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    InputAgentState,
    ModelCallLimitMiddleware,
    ToolCallRequest,
    ToolErrorMiddleware,
)
from langchain.agents.middleware.model_call_limit import ModelCallLimitExceededError
from langchain.tools import ToolException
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
from psycopg.rows import DictRow, RowFactory, TupleRow, dict_row
from pydantic import SecretStr

from agent import api
from agent.claim_work import ClaimWork
from agent.tools import CLAIM_TOOLS, QUEUE_TOOLS, ClaimContext, RunContext
from agent.usage import LUNA, LUNA_EFFORT

log = logging.getLogger(__name__)

ClaimAgent = CompiledStateGraph[Any, ClaimContext, Any, Any]
QueueAgent = CompiledStateGraph[Any, RunContext, Any, Any]

CLAIM_MODEL_CALLS = 30
QUEUE_MODEL_CALLS_PER_CLAIM = 6
QUEUE_MODEL_CALLS_TO_PLAN = 12
REMINDERS = 2
NO_DECISION = "The agent finished without recording a decision"
NO_SUMMARY = "The run finished without a summary."
STOPPED = "The run stopped before this claim was finished"
TAKE_OVER = (
    "This run stopped before it finished. The next run carried on with its claims."
)

_SAVERS: dict[str, BaseCheckpointSaver] = {}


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


def refusal(error: Exception, request: ToolCallRequest) -> str | None:
    """Show the model why a tool was refused; let any other error stop the agent."""
    if isinstance(error, api.Refused):
        return f"Refused with status {error}"
    if isinstance(error, ToolException):
        return f"Refused: {error}"
    return None


def refused(error: Exception) -> str:
    """Show the model why a tool was refused; let any other error stop the graph."""
    if isinstance(error, api.Refused):
        return f"Refused with status {error}"
    if isinstance(error, ToolException):
        return str(error)
    raise error


TOOL_NODE = ToolNode(CLAIM_TOOLS, handle_tool_errors=refused)


def postgres_connection() -> psycopg.Connection[DictRow]:
    """Open the checkpointer's connection with the three settings LangGraph asks
    for. psycopg's stubs miss the row_factory overload, so the casts are ours."""
    return cast(
        "psycopg.Connection[DictRow]",
        psycopg.connect(
            os.environ["DATABASE_URL"],
            autocommit=True,
            prepare_threshold=0,
            row_factory=cast("RowFactory[TupleRow]", dict_row),
            options="-c search_path=undercover",
        ),
    )


def checkpointer() -> BaseCheckpointSaver:
    """The claim graph's checkpointer: Postgres when DATABASE_URL is in the
    environment, in memory otherwise, as in the tests."""
    url = os.getenv("DATABASE_URL") or "memory"
    if url not in _SAVERS:
        if url == "memory":
            saver: BaseCheckpointSaver = InMemorySaver()
        else:
            saver = PostgresSaver(postgres_connection())
            saver.setup()
        _SAVERS[url] = saver
    return _SAVERS[url]


@contextmanager
def postgres_saver() -> Iterator[PostgresSaver]:
    """The checkpointer on a connection of its own, for the life of one use:
    Supabase closes connections that sit idle, and the agent's service may sit
    idle for hours between sign-offs."""
    saver = PostgresSaver(postgres_connection())
    saver.setup()
    try:
        yield saver
    finally:
        saver.conn.close()


def ask(text: str) -> InputAgentState:
    """Give an agent one message from the user."""
    return {"messages": [HumanMessage(text)]}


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


def trace(claim_id: str, thread_id: str) -> RunnableConfig:
    """Trace a claim's work to one Langfuse session, named after the claim and its
    thread, when the Langfuse keys are in the environment."""
    if not os.getenv("LANGFUSE_PUBLIC_KEY"):
        return {}
    return {
        "callbacks": [CallbackHandler()],
        "metadata": {"langfuse_session_id": f"{claim_id} {thread_id}"},
    }


def thread_config(claim_id: str, thread_id: str) -> RunnableConfig:
    """The config a claim's graph runs under: its thread, traced to one session."""
    config: RunnableConfig = {"configurable": {"thread_id": thread_id}}
    return config | trace(claim_id, thread_id)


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
    if claim["status"] == "in_progress":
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


def work_claim(claim_id: str, agent: ClaimAgent, run_id: str | None = None) -> str:
    """Work one claim, carrying on an interrupted one, and report how it ended."""
    claim = api.get_claim(claim_id)
    if claim["status"] == "in_progress":
        return carry_on(claim, agent, run_id)
    thread_id = str(uuid.uuid4())
    claim = api.start_claim(claim_id, thread_id)
    work = ClaimWork(claim_id, run_id, thread_id, claim["attempts"])
    reason = NO_DECISION
    try:
        run_graph(
            agent,
            start_state(claim_id),
            work,
            thread_config(claim_id, thread_id),
        )
    except Exception as error:  # a claim that fails must not stop the run
        reason = describe(error)
    return finish(claim_id, reason)


def carry_on(
    claim: dict[str, Any], agent: ClaimAgent, run_id: str | None = None
) -> str:
    """Carry on a claim in progress from where it stopped, without a new attempt."""
    claim_id, thread_id = claim["claim_id"], claim["thread_id"]
    config = thread_config(claim_id, thread_id)
    state = agent.get_state(config)
    work = ClaimWork(claim_id, run_id, thread_id, claim["attempts"])
    reason = NO_DECISION
    try:
        if state.next == ("approval",):
            run_graph(agent, Command(resume=claim["sign_off"]), work, config)
        elif state.next:
            run_graph(agent, None, work, config)
        else:
            reason = STOPPED
    except Exception as error:  # a claim that fails must not stop the run
        reason = describe(error)
    return finish(claim_id, reason)


def waiting() -> list[str]:
    """Return the ids of the claims waiting in the queue, oldest submitted first."""
    claims = sorted(api.list_claims(), key=lambda claim: claim["submitted_on"])
    return [claim["claim_id"] for claim in claims if claim["status"] == "waiting"]


def finish_stopped_run() -> None:
    """Finish the last run if a restart stopped it before it could finish."""
    run = api.get_latest_run()
    if run and run["status"] == "running":
        api.finish_run(run["run_id"], TAKE_OVER)


def pick_up(llm: BaseChatModel) -> None:
    """Carry on every claim a restart or a sign-off left in progress."""
    stopped = [
        claim["claim_id"]
        for claim in api.list_claims()
        if claim["status"] == "in_progress"
    ]
    if not stopped:
        return
    agent = claim_agent(llm)
    for claim_id in stopped:
        carry_on(api.get_claim(claim_id), agent)


def missed(run: RunContext) -> list[str]:
    """Return the waiting claims the run should still work: its own, then new ones."""
    ids = waiting()
    own = [claim_id for claim_id in ids if claim_id in run.started]
    new = [claim_id for claim_id in ids if claim_id not in run.started]
    return own + new[: run.cap - len(run.started)]


def queue_agent(llm: BaseChatModel, cap: int) -> QueueAgent:
    """Build the queue agent for a run, which keeps its conversation between turns."""
    calls = QUEUE_MODEL_CALLS_PER_CLAIM * cap + QUEUE_MODEL_CALLS_TO_PLAN
    middleware: list[AgentMiddleware[Any, Any]] = [
        ModelCallLimitMiddleware(run_limit=calls, exit_behavior="error"),
        ToolErrorMiddleware(refusal),
    ]
    return create_agent(
        llm,
        tools=QUEUE_TOOLS,
        system_prompt=api.get_instructions()["queue"],
        middleware=middleware,
        context_schema=RunContext,
        checkpointer=InMemorySaver(),
    )


def work_queue(run: RunContext, agent: QueueAgent) -> str:
    """Let the queue agent work the run, naming any claims it missed, and summarize."""
    # One tool call at a time, so the cap holds when several claims are handed over.
    config: RunnableConfig = {
        "configurable": {"thread_id": run.run_id},
        "max_concurrency": 1,
    }
    message = f"Please work the queue. This run can work up to {run.cap} claims."
    state = agent.invoke(ask(message), config, context=run)
    for _ in range(REMINDERS):
        left = missed(run)
        if not left:
            break
        reminder = (
            "These claims are still waiting within the run's cap: "
            f"{', '.join(left)}. Please work them, then finish with the summary."
        )
        state = agent.invoke(ask(reminder), config, context=run)
    return state["messages"][-1].text or NO_SUMMARY


def run_queue(cap: int | None, llm: BaseChatModel, claim_llm: BaseChatModel) -> None:
    """Work the queue with a queue agent, up to cap claims or every waiting
    claim, first carrying on with any claim a restart or a sign-off left
    in progress."""
    finish_stopped_run()
    pick_up(claim_llm)
    count = len(waiting())
    if count == 0:
        log.info("No claims are waiting")
        return
    cap = min(cap or count, count)
    run_id = api.start_run(cap)["run_id"]
    run = RunContext(
        run_id, cap, partial(work_claim, agent=claim_agent(claim_llm), run_id=run_id)
    )
    try:
        summary = work_queue(run, queue_agent(llm, cap))
    except Exception as error:
        api.finish_run(run_id, f"The run stopped: {describe(error)}")
        raise
    api.finish_run(run_id, summary)
    log.info(summary)
