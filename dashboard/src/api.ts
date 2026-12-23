export const statuses = [
  "waiting",
  "in_progress",
  "waiting_for_sign_off",
  "decided",
  "left_for_handler",
] as const;
export type Status = (typeof statuses)[number];
export type DecisionKind = "approve" | "decline" | "refer";
export type StepKind =
  "tool_call" | "tool_result" | "message" | "reading" | "error";

export interface ClaimSummary {
  claim_id: string;
  customer_name: string;
  claim_type: string;
  summary: string;
  amount_claimed: number;
  submitted_on: string;
  status: Status;
  decision: DecisionKind | null;
  payout: number | null;
}

export interface Item {
  description: string;
  category: string;
  amount: number;
}

export interface ClaimDocument {
  name: string;
  type: string;
  content: string;
}

export interface Decision {
  decision: DecisionKind;
  payout: number;
  section: string;
  reason: string;
  decided_at: string;
}

export interface Payment {
  amount: number;
  paid_at: string;
  signed_off_by: string | null;
  signed_off_at: string | null;
}

export interface SignOff {
  signed_off_by: string;
  signed_off_at: string;
}

export interface Claim {
  claim_id: string;
  policy_id: string;
  customer_id: string;
  customer_name: string;
  claim_type: string;
  submitted_on: string;
  incident_date: string;
  incident_location: string;
  summary: string;
  story: string;
  items: Item[];
  amount_claimed: number;
  documents: ClaimDocument[];
  status: Status;
  thread_id: string | null;
  attempts: number;
  evaluation_copy: boolean;
  evaluation_status: RunStatus | null;
  sign_off: SignOff | null;
  decision: Decision | null;
  payment: Payment | null;
}

export interface Policy {
  policy_id: string;
  customer_id: string;
  plan: string;
  add_ons: string[];
  purchased_on: string;
  sold_through: string;
  trip: {
    destination: string;
    departs_on: string;
    returns_on: string;
    trip_cost: number;
  };
  travelers: string[];
  status: string;
}

export interface PreviousClaim {
  claim_id: string;
  filed_on: string;
  incident_date: string;
  claim_type: string;
  summary: string;
  outcome: string;
  amount_paid: number;
}

export interface Handler {
  handler_id: string;
  name: string;
  role: string;
  can_approve_over_limit: boolean;
}

export interface Step {
  step_id: number;
  thread_id: string;
  kind: StepKind;
  content: string;
  created_at: string;
}

export type RunStatus = "running" | "finished" | "stopped";
export type EvaluationSet = "evaluation" | "held_out";

export interface RunClaim {
  claim_id: string;
  status: Status;
  decision: DecisionKind | null;
  payout: number | null;
  reason: string | null;
  payment_due: boolean;
  model_cost: number | null;
  active_seconds: number;
}

export interface Run {
  run_id: string;
  concurrency: number;
  status: RunStatus;
  evaluation_set: EvaluationSet | null;
  tiny: boolean;
  model: string;
  reasoning_effort: string | null;
  started_at: string;
  finished_at: string | null;
  seconds: number;
  model_cost: number | null;
  active_seconds: number;
  summary: string | null;
  claims: RunClaim[];
}

export interface EvaluationScores {
  decision_accuracy: number;
  accuracy: number;
  cost_of_mistakes: number;
  straight_through: number;
  model_cost_per_claim: number | null;
  seconds_per_claim: number;
  seconds: number;
}

export interface EvaluationSummary {
  run_id: string;
  status: RunStatus;
  concurrency: number;
  evaluation_set: EvaluationSet;
  tiny: boolean;
  model: string;
  reasoning_effort: string | null;
  started_at: string;
  finished_at: string | null;
  claim_count: number;
  decided_count: number;
  scores: EvaluationScores | null;
}

export interface ScoredClaim {
  claim_id: string;
  status: Status;
  agent_decision: DecisionKind;
  agent_payout: number;
  reason: string | null;
  handler_decision: DecisionKind;
  handler_payout: number;
  correct: boolean;
  mistake_cost: number;
  model_cost: number | null;
  active_seconds: number;
  decided: boolean;
}

export interface Evaluation extends EvaluationSummary {
  claims: ScoredClaim[];
}

export interface Instructions {
  claim: string;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  if (!response.ok) {
    const body = (await response.json()) as { detail?: unknown };
    const detail =
      typeof body.detail === "string" ? body.detail : "The request failed";
    throw new ApiError(response.status, detail);
  }
  return (await response.json()) as T;
}

function post<T>(path: string, body: object): Promise<T> {
  return request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

const evaluationsPath = "/api/evaluations";

const claimPath = (claimId: string) =>
  `/api/claims/${encodeURIComponent(claimId)}`;

export const api = {
  listClaims: () => request<ClaimSummary[]>("/api/claims"),
  getClaim: (claimId: string) => request<Claim>(claimPath(claimId)),
  listSteps: (claimId: string) =>
    request<Step[]>(`${claimPath(claimId)}/steps`),
  getPolicy: (policyId: string) =>
    request<Policy>(`/api/policies/${encodeURIComponent(policyId)}`),
  getClaimHistory: (customerId: string) =>
    request<PreviousClaim[]>(
      `/api/customers/${encodeURIComponent(customerId)}/claims`,
    ),
  getInstructions: () => request<Instructions>("/api/instructions"),
  listHandlers: () => request<Handler[]>("/api/handlers"),
  getLatestRun: () => request<Run | null>("/api/runs/latest"),
  startDispatch: (concurrency: number) =>
    post<{ status: "accepted" }>("/api/dispatches", { concurrency }),
  listEvaluations: () => request<EvaluationSummary[]>(evaluationsPath),
  getEvaluation: (runId: string) =>
    request<Evaluation>(`${evaluationsPath}/${encodeURIComponent(runId)}`),
  startEvaluation: (
    concurrency: number,
    evaluationSet: EvaluationSet,
    tiny: boolean,
  ) =>
    post<{ status: "accepted" }>(evaluationsPath, {
      concurrency,
      evaluation_set: evaluationSet,
      tiny,
    }),
  signOff: (claimId: string, handlerId: string) =>
    post<Claim>(`${claimPath(claimId)}/sign-off`, { handler_id: handlerId }),
};
