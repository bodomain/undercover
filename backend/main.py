"""The UnderCover backend."""

import json
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import httpx
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query
from sqlalchemy import Connection, RowMapping, delete, insert, select, update

from backend.database import (
    claim_view,
    claims,
    customers,
    decisions,
    engine,
    handlers,
    payments,
    policies,
    prepare,
    runs,
    settings,
    steps,
    todos,
)
from backend.documents import contents, search, sections, titles
from backend.models import (
    Claim,
    ClaimSummary,
    Decision,
    DecisionRequest,
    DocumentName,
    FailureRequest,
    FinishRequest,
    Handler,
    Instructions,
    Payment,
    PaymentRequest,
    PayoutRequest,
    PayoutResult,
    PayoutStep,
    Policy,
    PreviousClaim,
    Run,
    RunRequest,
    Section,
    SectionMatch,
    SignOff,
    SignOffRequest,
    StartRequest,
    Step,
    StepKind,
    StepRequest,
    Todo,
    TodosRequest,
)
from backend.payout import work_out_payout

INSTRUCTIONS = Path(__file__).parent / "instructions"
ATTEMPTS = 2
NOTIFY_TIMEOUT = 5


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Create the database's tables and seed an empty database on startup."""
    prepare(engine())
    yield


app = FastAPI(title="UnderCover", lifespan=lifespan)


def database() -> Iterator[Connection]:
    """Open the database for one request and commit if the request succeeds."""
    with engine().connect() as connection, connection.begin():
        yield connection


Database = Annotated[Connection, Depends(database)]


def now() -> str:
    """Return the current time in UTC, precise enough to order by."""
    return datetime.now(UTC).isoformat()


def dollars(amount: float) -> str:
    """Format an amount like $1,250.00."""
    return f"${amount:,.2f}"


def approval_limit(db: Connection) -> float:
    """Return the largest payout that can be paid without a handler's sign-off."""
    return db.execute(select(settings.c.payout_approval_limit)).scalar_one()


def find_claim(db: Connection, claim_id: str) -> RowMapping:
    """Return one claim's row, or raise a 404."""
    row = (
        db.execute(select(claim_view).where(claim_view.c.claim_id == claim_id))
        .mappings()
        .fetchone()
    )
    if row is None:
        raise HTTPException(404, f"Claim {claim_id} not found")
    return row


def find_policy(db: Connection, policy_id: str) -> str:
    """Return one policy's record, or raise a 404."""
    row = (
        db.execute(select(policies.c.record).where(policies.c.policy_id == policy_id))
        .mappings()
        .fetchone()
    )
    if row is None:
        raise HTTPException(404, f"Policy {policy_id} not found")
    return row["record"]


def to_summary(row: RowMapping) -> ClaimSummary:
    """Build a claim's line in the queue from its row."""
    return ClaimSummary(
        **json.loads(row["record"])
        | {
            "status": row["status"],
            "customer_name": row["customer_name"],
            "decision": row["decision"],
            "payout": row["payout"],
        }
    )


def to_claim(row: RowMapping) -> Claim:
    """Build a claim in full, with its sign-off, decision and payment, from its row."""
    decision = None
    if row["decision"] is not None:
        decision = Decision(**{field: row[field] for field in Decision.model_fields})
    payment = None
    if row["paid_at"] is not None:
        payment = Payment(
            amount=row["amount"],
            paid_at=row["paid_at"],
            signed_off_by=row["paid_signed_off_by"],
            signed_off_at=row["paid_signed_off_at"],
        )
    sign_off = None
    if row["signed_off_by"] is not None:
        sign_off = SignOff(
            signed_off_by=row["signed_off_by"], signed_off_at=row["signed_off_at"]
        )
    return Claim(
        **json.loads(row["record"])
        | {
            "status": row["status"],
            "customer_name": row["customer_name"],
            "thread_id": row["thread_id"],
            "attempts": row["attempts"],
            "sign_off": sign_off,
            "decision": decision,
            "payment": payment,
        }
    )


def pay(
    db: Connection,
    claim_id: str,
    amount: float,
    signed_off_by: str | None,
    signed_off_at: str | None,
) -> Payment:
    """Record a payment on a claim, with the sign-off it needed, if it needed one."""
    payment = Payment(
        amount=amount,
        paid_at=now(),
        signed_off_by=signed_off_by,
        signed_off_at=signed_off_at,
    )
    db.execute(
        insert(payments).values(
            claim_id=claim_id,
            amount=payment.amount,
            paid_at=payment.paid_at,
            signed_off_by=payment.signed_off_by,
            signed_off_at=payment.signed_off_at,
        )
    )
    return payment


def add_step(
    db: Connection, claim_id: str, thread_id: str, kind: StepKind, content: str
) -> Step:
    """Add one step of the agent's work to a claim."""
    created_at = now()
    step_id = db.execute(
        insert(steps)
        .values(
            claim_id=claim_id,
            thread_id=thread_id,
            kind=kind,
            content=content,
            created_at=created_at,
        )
        .returning(steps.c.step_id)
    ).scalar_one()
    return Step(
        step_id=step_id,
        thread_id=thread_id,
        kind=kind,
        content=content,
        created_at=created_at,
    )


def find_run(db: Connection, run_id: str) -> Run:
    """Return one run with its to-do list, or raise a 404."""
    row = db.execute(select(runs).where(runs.c.run_id == run_id)).mappings().fetchone()
    if row is None:
        raise HTTPException(404, f"Run {run_id} not found")
    todo_rows = db.execute(
        select(todos.c.content, todos.c.status)
        .where(todos.c.run_id == run_id)
        .order_by(todos.c.position)
    ).mappings()
    return Run(**row, todos=[Todo(**todo) for todo in todo_rows])


def running_run(db: Connection, run_id: str) -> Run:
    """Return a run that is still running, or raise a 404 or a 409."""
    run = find_run(db, run_id)
    if run.status != "running":
        raise HTTPException(409, f"Run {run_id} has finished")
    return run


def not_held(claim_id: str) -> HTTPException:
    """The 409 for a claim that isn't waiting for a handler's sign-off."""
    return HTTPException(409, f"Claim {claim_id} is not waiting for sign-off")


@app.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}


@app.get("/api/claims", operation_id="list_claims")
def list_claims(db: Database) -> list[ClaimSummary]:
    """List every claim in the queue, in id order."""
    rows = db.execute(select(claim_view).order_by(claim_view.c.claim_id)).mappings()
    return [to_summary(row) for row in rows]


@app.get("/api/claims/{claim_id}", operation_id="get_claim")
def get_claim(claim_id: str, db: Database) -> Claim:
    """Get one claim in full: the story, the items claimed and the documents."""
    return to_claim(find_claim(db, claim_id))


@app.get("/api/policies/{policy_id}", operation_id="get_policy")
def get_policy(policy_id: str, db: Database) -> Policy:
    """Get a policy: the plan, add-ons, purchase date, trip and travelers."""
    return Policy(**json.loads(find_policy(db, policy_id)))


@app.get("/api/customers/{customer_id}/claims", operation_id="get_claim_history")
def get_claim_history(customer_id: str, db: Database) -> list[PreviousClaim]:
    """Get a customer's earlier claims, with the outcome and the amount paid."""
    row = (
        db.execute(
            select(customers.c.record).where(customers.c.customer_id == customer_id)
        )
        .mappings()
        .fetchone()
    )
    if row is None:
        raise HTTPException(404, f"Customer {customer_id} not found")
    return [
        PreviousClaim(**claim) for claim in json.loads(row["record"])["previous_claims"]
    ]


@app.get("/api/instructions", operation_id="get_instructions")
def get_instructions(db: Database) -> Instructions:
    """Get the agent's instructions for running the queue and for working a claim."""
    queue = (INSTRUCTIONS / "queue.md").read_text(encoding="utf-8")
    claim = (INSTRUCTIONS / "claim.md").read_text(encoding="utf-8")
    return Instructions(queue=queue, claim=f"{claim}\n{contents(db)}")


@app.get("/api/documents/search", operation_id="search_documents")
def search_documents(
    query: Annotated[str, Query(min_length=1)], db: Database
) -> list[SectionMatch]:
    """Find the sections of the wording and the manual that mention a word or phrase."""
    return search(db, query)


@app.get("/api/documents/{document}/sections/{number}", operation_id="read_section")
def read_section(document: DocumentName, number: int, db: Database) -> Section:
    """Read one section of the policy wording or the claims manual in full."""
    for section in sections(db, document):
        if section.number == number:
            return section
    title = titles(db)[document].lower()
    raise HTTPException(404, f"Section {number} of the {title} not found")


@app.post("/api/payout", operation_id="calculate_payout")
def calculate_payout(request: PayoutRequest, db: Database) -> PayoutResult:
    """Work out the payout on an approved claim with UnderCover's payout rules."""
    result = work_out_payout(
        json.loads(find_policy(db, request.policy_id)),
        request.benefit,
        request.lines,
        request.paid_by_others,
        approval_limit(db),
    )
    return PayoutResult(
        calculation=[PayoutStep(**entry) for entry in result["calculation"]],
        payout=result["payout"],
        needs_sign_off=result["needs_sign_off"],
    )


@app.get("/api/handlers", operation_id="list_handlers")
def list_handlers(db: Database) -> list[Handler]:
    """List the claims handlers."""
    rows = db.execute(select(handlers).order_by(handlers.c.handler_id)).mappings()
    return [Handler(**row) for row in rows]


@app.post("/api/claims/{claim_id}/start", operation_id="start_claim")
def start_claim(claim_id: str, request: StartRequest, db: Database) -> Claim:
    """Start work on a waiting claim, which moves it to in progress."""
    if find_claim(db, claim_id)["status"] != "waiting":
        raise HTTPException(409, f"Claim {claim_id} is not waiting")
    db.execute(
        update(claims)
        .where(claims.c.claim_id == claim_id)
        .values(
            status="in_progress",
            thread_id=request.thread_id,
            attempts=claims.c.attempts + 1,
        )
    )
    return to_claim(find_claim(db, claim_id))


@app.post("/api/claims/{claim_id}/steps", operation_id="record_step")
def record_step(claim_id: str, request: StepRequest, db: Database) -> Step:
    """Record one step of the agent's work on a claim."""
    thread_id = find_claim(db, claim_id)["thread_id"]
    if thread_id is None:
        raise HTTPException(409, f"Claim {claim_id} has not been started")
    return add_step(db, claim_id, thread_id, request.kind, request.content)


@app.get("/api/claims/{claim_id}/steps", operation_id="list_steps")
def list_steps(claim_id: str, db: Database) -> list[Step]:
    """List the steps of the agent's work on a claim, in order."""
    find_claim(db, claim_id)
    stmt = (
        select(
            steps.c.step_id,
            steps.c.thread_id,
            steps.c.kind,
            steps.c.content,
            steps.c.created_at,
        )
        .where(steps.c.claim_id == claim_id)
        .order_by(steps.c.step_id)
    )
    return [Step(**row) for row in db.execute(stmt).mappings()]


@app.post("/api/claims/{claim_id}/decision", operation_id="record_decision")
def record_decision(claim_id: str, request: DecisionRequest, db: Database) -> Claim:
    """Record the decision on a claim; an approval over the limit waits for sign-off."""
    claim = find_claim(db, claim_id)
    payout = round(request.payout, 2)
    if claim["decision"] is not None:
        if claim["decision"] == request.decision and claim["payout"] == payout:
            return to_claim(claim)  # a repeat of the recorded decision is done
        raise HTTPException(409, f"A decision is already recorded on {claim_id}")
    if claim["status"] != "in_progress":
        raise HTTPException(409, f"Claim {claim_id} is not in progress")
    held = request.decision == "approve" and payout > approval_limit(db)
    db.execute(
        insert(decisions).values(
            claim_id=claim_id,
            decision=request.decision,
            payout=payout,
            section=request.section,
            reason=request.reason,
            decided_at=now(),
        )
    )
    db.execute(
        update(claims)
        .where(claims.c.claim_id == claim_id)
        .values(status="waiting_for_sign_off" if held else "decided")
    )
    return to_claim(find_claim(db, claim_id))


@app.post("/api/claims/{claim_id}/payment", operation_id="pay_claim")
def pay_claim(claim_id: str, request: PaymentRequest, db: Database) -> Payment:
    """Pay an approved claim its payout, unless it needs a handler's sign-off."""
    claim = find_claim(db, claim_id)
    if claim["decision"] != "approve":
        raise HTTPException(409, f"Claim {claim_id} has not been approved")
    if claim["status"] == "waiting_for_sign_off":
        raise HTTPException(
            403,
            f"A payout over {dollars(approval_limit(db))} needs a handler's sign-off",
        )
    if round(request.amount, 2) != claim["payout"]:
        raise HTTPException(
            422, f"The amount must be the approved payout of {dollars(claim['payout'])}"
        )
    if claim["paid_at"] is not None:
        return Payment(  # a repeat of the recorded payment is done
            amount=claim["amount"],
            paid_at=claim["paid_at"],
            signed_off_by=claim["paid_signed_off_by"],
            signed_off_at=claim["paid_signed_off_at"],
        )
    payment = pay(
        db, claim_id, claim["payout"], claim["signed_off_by"], claim["signed_off_at"]
    )
    if claim["status"] == "in_progress":  # a signed-off payout ends the claim
        db.execute(
            update(claims).where(claims.c.claim_id == claim_id).values(status="decided")
        )
    return payment


@app.post("/api/claims/{claim_id}/sign-off", operation_id="sign_off_claim")
def sign_off_claim(
    claim_id: str,
    request: SignOffRequest,
    background: BackgroundTasks,
    db: Database,
) -> Claim:
    """Record a handler's sign-off on a held payout, which hands the claim back."""
    claim = find_claim(db, claim_id)
    if claim["status"] != "waiting_for_sign_off":
        raise not_held(claim_id)
    row = (
        db.execute(select(handlers).where(handlers.c.handler_id == request.handler_id))
        .mappings()
        .fetchone()
    )
    if row is None:
        raise HTTPException(404, f"Handler {request.handler_id} not found")
    handler = Handler(**row)
    if not handler.can_approve_over_limit:
        raise HTTPException(
            403,
            f"{handler.name} can't sign off payouts over {dollars(approval_limit(db))}",
        )
    # Saved in a transaction of its own, before the agent is told: a sign-off
    # reaches the agent only once it is saved. The status in the WHERE closes
    # the race with a second sign-off arriving alongside this one.
    with engine().connect() as connection, connection.begin():
        signed_off = connection.execute(
            update(claims)
            .where(claims.c.claim_id == claim_id)
            .where(claims.c.status == "waiting_for_sign_off")
            .values(
                status="in_progress",
                signed_off_by=handler.name,
                signed_off_at=now(),
            )
        )
    if signed_off.rowcount == 0:
        raise not_held(claim_id)
    background.add_task(notify, claim_id)
    return to_claim(find_claim(db, claim_id))


def notify(claim_id: str) -> None:
    """Tell the agent's service to pick the claim back up, if it can be reached."""
    agent = os.getenv("UNDERCOVER_AGENT", "http://127.0.0.1:8002")
    with suppress(httpx.HTTPError):  # the sign-off stands; the next run picks it up
        httpx.post(f"{agent}/api/claims/{claim_id}/signed-off", timeout=NOTIFY_TIMEOUT)


@app.post("/api/claims/{claim_id}/failure", operation_id="fail_claim")
def fail_claim(claim_id: str, request: FailureRequest, db: Database) -> Claim:
    """Put a failed claim back in the queue, or leave it for a handler after two."""
    claim = find_claim(db, claim_id)
    if claim["status"] != "in_progress":
        raise HTTPException(409, f"Claim {claim_id} is not in progress")
    add_step(db, claim_id, claim["thread_id"], "error", request.reason)
    status = "left_for_handler" if claim["attempts"] >= ATTEMPTS else "waiting"
    db.execute(
        update(claims).where(claims.c.claim_id == claim_id).values(status=status)
    )
    return to_claim(find_claim(db, claim_id))


@app.post("/api/runs", operation_id="start_run")
def start_run(request: RunRequest, db: Database) -> Run:
    """Start a run of the agent on the queue, with an empty to-do list."""
    run_id = str(uuid.uuid4())
    db.execute(
        insert(runs).values(
            run_id=run_id,
            cap=request.cap,
            status="running",
            started_at=now(),
            finished_at=None,
            summary=None,
        )
    )
    return find_run(db, run_id)


@app.get("/api/runs/latest", operation_id="get_latest_run")
def get_latest_run(db: Database) -> Run | None:
    """Get the newest run with its to-do list, or nothing before the first run."""
    row = (
        db.execute(
            select(runs.c.run_id).order_by(
                runs.c.started_at.desc(), runs.c.run_id.desc()
            )
        )
        .mappings()
        .fetchone()
    )
    return None if row is None else find_run(db, row["run_id"])


@app.put("/api/runs/{run_id}/todos", operation_id="write_todos")
def write_todos(run_id: str, request: TodosRequest, db: Database) -> Run:
    """Replace the to-do list of a running run."""
    running_run(db, run_id)
    db.execute(delete(todos).where(todos.c.run_id == run_id))
    db.execute(
        insert(todos),
        [
            {
                "run_id": run_id,
                "position": position,
                "content": todo.content,
                "status": todo.status,
            }
            for position, todo in enumerate(request.todos)
        ],
    )
    return find_run(db, run_id)


@app.post("/api/runs/{run_id}/finish", operation_id="finish_run")
def finish_run(run_id: str, request: FinishRequest, db: Database) -> Run:
    """Finish a run with the agent's summary for the handlers."""
    running_run(db, run_id)
    db.execute(
        update(runs)
        .where(runs.c.run_id == run_id)
        .values(status="finished", finished_at=now(), summary=request.summary)
    )
    return find_run(db, run_id)
