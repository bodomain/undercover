"""The shapes of the backend's requests and responses."""

from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from backend import payout

Status = Literal[
    "waiting", "in_progress", "waiting_for_sign_off", "decided", "left_for_handler"
]
DecisionKind = Literal["approve", "decline", "refer"]
StepKind = Literal["tool_call", "tool_result", "message", "reading", "error"]
EvaluationSet = Literal["evaluation", "held_out"]
RunStatus = Literal["running", "finished", "stopped"]
DocumentName = Literal["policy_wording", "claims_manual"]


class Item(BaseModel):
    description: str
    category: str
    amount: float


class Document(BaseModel):
    name: str
    type: str
    content: str


class Decision(BaseModel):
    decision: DecisionKind
    payout: float
    section: str
    reason: str
    decided_at: str


class SignOff(BaseModel):
    signed_off_by: str
    signed_off_at: str


class Payment(BaseModel):
    amount: float
    paid_at: str
    signed_off_by: str | None
    signed_off_at: str | None


class ClaimSummary(BaseModel):
    claim_id: str
    customer_name: str
    claim_type: str
    summary: str
    amount_claimed: float
    submitted_on: str
    status: Status
    decision: DecisionKind | None
    payout: float | None


class Claim(BaseModel):
    claim_id: str
    policy_id: str
    customer_id: str
    customer_name: str
    claim_type: str
    submitted_on: str
    incident_date: str
    incident_location: str
    summary: str
    story: str
    items: list[Item]
    amount_claimed: float
    documents: list[Document]
    status: Status
    thread_id: str | None
    attempts: int
    evaluation_copy: bool
    evaluation_status: RunStatus | None = None
    sign_off: SignOff | None
    decision: Decision | None
    payment: Payment | None


class Trip(BaseModel):
    destination: str
    departs_on: str
    returns_on: str
    trip_cost: float


class Policy(BaseModel):
    policy_id: str
    customer_id: str
    plan: str
    add_ons: list[str]
    purchased_on: str
    sold_through: str
    trip: Trip
    travelers: list[str]
    status: str


class PreviousClaim(BaseModel):
    claim_id: str
    filed_on: str
    incident_date: str
    claim_type: str
    summary: str
    outcome: str
    amount_paid: float


class Handler(BaseModel):
    handler_id: str
    name: str
    role: str
    can_approve_over_limit: bool


class Step(BaseModel):
    step_id: int
    thread_id: str
    kind: StepKind
    content: str
    created_at: str


class Instructions(BaseModel):
    claim: str


class Section(BaseModel):
    document: DocumentName
    document_title: str
    number: int
    title: str
    text: str


class SectionMatch(BaseModel):
    document: DocumentName
    number: int
    title: str
    excerpts: list[str]


class StartRequest(BaseModel):
    thread_id: str = Field(min_length=1)


class StepRequest(BaseModel):
    kind: StepKind
    content: str = Field(min_length=1)


class DecisionRequest(BaseModel):
    decision: DecisionKind
    payout: float = Field(
        ge=0, description="In US dollars, 0 for a decline or referral"
    )
    section: str = Field(
        min_length=1, description="The sections of the wording and the manual relied on"
    )
    reason: str = Field(
        min_length=1, description="Two or three sentences explaining the decision"
    )

    @model_validator(mode="after")
    def check_payout(self) -> Self:
        """An approval pays something, and a decline or referral pays nothing."""
        if self.decision == "approve" and self.payout == 0:
            raise ValueError("An approval needs a payout above zero")
        if self.decision != "approve" and self.payout != 0:
            raise ValueError("A decline or a referral has a payout of zero")
        return self


class PaymentRequest(BaseModel):
    amount: float = Field(gt=0, description="The approved payout in US dollars")


class SignOffRequest(BaseModel):
    handler_id: str


class FailureRequest(BaseModel):
    reason: str = Field(min_length=1, description="What went wrong")


class DispatchRequest(BaseModel):
    concurrency: int = Field(strict=True, ge=1, le=25)


class EvaluationRequest(DispatchRequest):
    evaluation_set: EvaluationSet
    tiny: bool


class RunRequest(DispatchRequest):
    evaluation_set: EvaluationSet | None
    tiny: bool
    model: str
    reasoning_effort: str | None


class FinishRequest(BaseModel):
    status: Literal["finished", "stopped"]


class RunClaim(BaseModel):
    claim_id: str
    status: Status
    decision: DecisionKind | None
    payout: float | None
    payment_due: bool
    reason: str | None
    model_cost: float | None
    active_seconds: float


class Run(BaseModel):
    run_id: str
    status: RunStatus
    concurrency: int
    evaluation_set: EvaluationSet | None
    tiny: bool
    model: str
    reasoning_effort: str | None
    started_at: str
    finished_at: str | None
    seconds: float
    model_cost: float | None
    active_seconds: float
    claims: list[RunClaim]
    summary: str | None


class EvaluationScores(BaseModel):
    decision_accuracy: float
    accuracy: float
    cost_of_mistakes: float
    straight_through: float
    model_cost_per_claim: float | None
    seconds_per_claim: float
    seconds: float


class ScoredClaim(BaseModel):
    claim_id: str
    status: Status
    agent_decision: DecisionKind
    agent_payout: float
    reason: str | None
    handler_decision: DecisionKind
    handler_payout: float
    correct: bool
    mistake_cost: float
    model_cost: float | None
    active_seconds: float
    decided: bool


class EvaluationSummary(BaseModel):
    run_id: str
    status: RunStatus
    concurrency: int
    evaluation_set: EvaluationSet
    tiny: bool
    model: str
    reasoning_effort: str | None
    started_at: str
    finished_at: str | None
    claim_count: int
    decided_count: int
    scores: EvaluationScores | None


class Evaluation(EvaluationSummary):
    claims: list[ScoredClaim]


class PayoutRequest(BaseModel):
    policy_id: str = Field(description="The customer's policy id")
    benefit: payout.Benefit = Field(description="The benefit the claim is paid under")
    lines: list[payout.Line] = Field(
        description="The covered items and expenses, with any excluded ones left out"
    )
    paid_by_others: float = Field(
        ge=0,
        description="Anything others have paid or refunded for the same loss",
    )


class PayoutStep(BaseModel):
    step: str
    amount: float


class PayoutResult(BaseModel):
    calculation: list[PayoutStep]
    payout: float
    needs_sign_off: bool


class ModelUsage(BaseModel):
    response_id: str = Field(min_length=1)
    segment_id: str
    run_id: str | None
    thread_id: str
    attempt: int = Field(ge=1)
    model: str
    input_tokens: int | None = Field(ge=0)
    cached_input_tokens: int | None = Field(ge=0)
    cache_write_tokens: int | None = Field(ge=0)
    output_tokens: int | None = Field(ge=0)
    cost: float | None = Field(ge=0)


class ClaimWorkTime(BaseModel):
    segment_id: str
    run_id: str | None
    thread_id: str
    attempt: int = Field(ge=1)
    seconds: float = Field(ge=0)
