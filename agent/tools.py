"""The agents' tools. The claim agent's tools, list_claims and write_todos call the
backend operations they are named after, and work_claim hands a claim to a claim agent.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated

from langchain.tools import ToolException, ToolRuntime, tool

from agent import api


@dataclass
class ClaimContext:
    """The claim a claim agent is working on."""

    claim_id: str


@dataclass
class RunContext:
    """A queue agent's run: its cap, how to work a claim, and the claims started."""

    run_id: str
    cap: int
    work_claim: Callable[[str], str]
    started: set[str] = field(default_factory=set)


@tool
def get_claim(runtime: ToolRuntime[ClaimContext]) -> str:
    """Get your claim in full: the story, the items claimed and the documents."""
    return json.dumps(api.get_claim(runtime.context.claim_id))


@tool
def get_policy(policy_id: str) -> str:
    """Get a policy: the plan, add-ons, purchase date, trip and travelers."""
    return json.dumps(api.get_policy(policy_id))


@tool
def get_claim_history(customer_id: str) -> str:
    """Get a customer's earlier claims, with the outcome and the amount paid."""
    return json.dumps(api.get_claim_history(customer_id))


@tool
def search_documents(query: str) -> str:
    """Find the sections of the wording and the manual containing one word or phrase."""
    return json.dumps(api.search_documents(query))


@tool(response_format="content_and_artifact")
def read_section(
    document: api.DocumentName, number: int
) -> tuple[str, tuple[api.StepKind, str]]:
    """Read one section of the policy wording or the claims manual in full."""
    section = api.read_section(document, number)
    read = f"{section['document_title']}, section {number}: {section['title']}"
    return json.dumps(section), ("reading", read)


@tool
def calculate_payout(
    policy_id: Annotated[str, "The customer's policy id"],
    benefit: api.Benefit,
    lines: list[api.PayoutLine],
    paid_by_others: Annotated[
        float, "Anything others have paid or refunded for the same loss, 0 if none"
    ],
) -> str:
    """Work out the payout on an approved claim with UnderCover's payout rules."""
    return json.dumps(api.calculate_payout(policy_id, benefit, lines, paid_by_others))


@tool
def record_decision(
    decision: api.DecisionKind,
    payout: Annotated[float, "In US dollars, and 0 for a decline or a referral"],
    section: Annotated[str, "The sections of the wording and the manual relied on"],
    reason: Annotated[str, "Two or three plain sentences for a colleague"],
    runtime: ToolRuntime[ClaimContext],
) -> str:
    """Record the decision on your claim, once; an approval over the limit waits."""
    claim_id = runtime.context.claim_id
    return json.dumps(api.record_decision(claim_id, decision, payout, section, reason))


@tool
def pay_claim(amount: float, runtime: ToolRuntime[ClaimContext]) -> str:
    """Pay your approved claim its payout, unless it needs a handler's sign-off."""
    return json.dumps(api.pay_claim(runtime.context.claim_id, amount))


@tool
def list_claims() -> str:
    """List every claim in the queue, in id order, with its status and decision."""
    return json.dumps(api.list_claims())


@tool
def write_todos(todos: list[api.Todo], runtime: ToolRuntime[RunContext]) -> str:
    """Replace the run's to-do list, sending every item with its current status."""
    return json.dumps(api.write_todos(runtime.context.run_id, todos))


@tool
def work_claim(claim_id: str, runtime: ToolRuntime[RunContext]) -> str:
    """Hand one claim to a new claim agent, which reports back in one line."""
    run = runtime.context
    if claim_id not in run.started and len(run.started) >= run.cap:
        started = ", ".join(sorted(run.started))
        raise ToolException(
            f"this run can work {run.cap} claims, and has started {started}"
        )
    report = run.work_claim(claim_id)
    run.started.add(claim_id)
    return report


CLAIM_TOOLS = [
    get_claim,
    get_policy,
    get_claim_history,
    search_documents,
    read_section,
    record_decision,
    calculate_payout,
    pay_claim,
]
QUEUE_TOOLS = [list_claims, write_todos, work_claim]
