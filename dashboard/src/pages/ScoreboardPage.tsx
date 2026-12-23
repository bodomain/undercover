import { useCallback, useState } from "react";
import { Link, useParams } from "react-router";
import {
  api,
  type EvaluationScores,
  type EvaluationSet,
  type EvaluationSummary,
  type ScoredClaim,
} from "../api";
import { DecisionChip, RunChip } from "../components/Chips";
import { Message } from "../components/Message";
import { RunForm } from "../components/RunForm";
import { modelCost, money, seconds } from "../format";
import { claimPage, evaluationPage, SCOREBOARD_PAGE } from "../paths";
import { REFRESH_MS, useLoad } from "../useLoad";

const setNames: Record<EvaluationSet, string> = {
  evaluation: "Evaluation set",
  held_out: "Held-out set",
};
const percent = new Intl.NumberFormat("en-US", {
  style: "percent",
  maximumFractionDigits: 1,
});
const startedAt = new Intl.DateTimeFormat("en-US", {
  dateStyle: "medium",
  timeStyle: "short",
});

interface Measure {
  key: keyof EvaluationScores;
  label: string;
  format: (value: number | null) => string;
}

const percentage = (value: number | null) => percent.format(value ?? 0);
const duration = (value: number | null) => seconds(value ?? 0);
const measures: Measure[] = [
  { key: "decision_accuracy", label: "Decision accuracy", format: percentage },
  { key: "accuracy", label: "Accuracy", format: percentage },
  {
    key: "cost_of_mistakes",
    label: "Cost of mistakes",
    format: (value) => money(value ?? 0),
  },
  {
    key: "straight_through",
    label: "Straight-through rate",
    format: percentage,
  },
  {
    key: "model_cost_per_claim",
    label: "Model cost per claim",
    format: modelCost,
  },
  { key: "seconds_per_claim", label: "Time per claim", format: duration },
  { key: "seconds", label: "Run time", format: duration },
];

function measureValue(scores: EvaluationScores | null, measure: Measure) {
  return scores ? measure.format(scores[measure.key]) : "—";
}

function setLabel(run: EvaluationSummary) {
  return `${setNames[run.evaluation_set]} · ${run.tiny ? "Tiny" : "Full"}`;
}

export function ScoreboardPage() {
  const {
    data: evaluations,
    error,
    reload,
  } = useLoad(api.listEvaluations, REFRESH_MS);
  const [evaluationSet, setEvaluationSet] =
    useState<EvaluationSet>("evaluation");
  const [tiny, setTiny] = useState(false);
  return (
    <>
      <h1>Scoreboard</h1>
      <section className="panel" aria-labelledby="evaluation-form-title">
        <h2 id="evaluation-form-title">New evaluation</h2>
        <RunForm
          action="Start evaluation"
          start={(n) => api.startEvaluation(n, evaluationSet, tiny)}
          onAccepted={reload}
          busy={evaluations?.some((run) => run.status === "running")}
        >
          <label>
            Claim set
            <select
              value={evaluationSet}
              onChange={(event) => {
                setEvaluationSet(
                  event.target.value === "held_out" ? "held_out" : "evaluation",
                );
              }}
            >
              <option value="evaluation">{setNames.evaluation}</option>
              <option value="held_out">{setNames.held_out}</option>
            </select>
          </label>
          <label>
            Claims to work
            <select
              value={tiny ? "tiny" : "full"}
              onChange={(event) => {
                setTiny(event.target.value === "tiny");
              }}
            >
              <option value="full">Full set</option>
              <option value="tiny">Tiny set (5 claims)</option>
            </select>
          </label>
        </RunForm>
      </section>
      {error && <Message error={error} />}
      {evaluations && <EvaluationList runs={evaluations} />}
    </>
  );
}

function EvaluationList({ runs }: Readonly<{ runs: EvaluationSummary[] }>) {
  return (
    <section className="panel" aria-labelledby="evaluation-list-title">
      <h2 id="evaluation-list-title">Evaluations</h2>
      {runs.length === 0 ? (
        <p className="muted">No evaluations yet.</p>
      ) : (
        <div className="table-scroll">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Evaluation</th>
                <th scope="col">Status</th>
                {measures.map((measure) => (
                  <th key={measure.key} scope="col" className="num">
                    {measure.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {runs.map((run) => (
                <tr key={run.run_id}>
                  <th scope="row">
                    <Link to={evaluationPage(run.run_id)}>{setLabel(run)}</Link>
                    <div className="muted small nowrap">
                      {startedAt.format(new Date(run.started_at))}
                    </div>
                    <div className="muted small">
                      {run.model} · {run.reasoning_effort ?? "None"} · N=
                      {run.concurrency}
                    </div>
                  </th>
                  <td>
                    <RunChip status={run.status} />
                  </td>
                  {measures.map((measure) => (
                    <td key={measure.key} className="num mono">
                      {measureValue(run.scores, measure)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export function EvaluationPage() {
  const { runId = "" } = useParams();
  const load = useCallback(() => api.getEvaluation(runId), [runId]);
  const { data: evaluation, error } = useLoad(load, REFRESH_MS);

  return (
    <>
      <Link to={SCOREBOARD_PAGE}>Back to scoreboard</Link>
      {error && <Message error={error} />}
      {!error && !evaluation && <Message />}
      {evaluation && (
        <>
          <div className="run-heading evaluation-heading">
            <h1>{setLabel(evaluation)}</h1>
            <RunChip status={evaluation.status} />
          </div>
          <section className="panel" aria-labelledby="evaluation-results-title">
            <h2 id="evaluation-results-title">Run results</h2>
            <p className="muted">
              {evaluation.model} · Reasoning{" "}
              {evaluation.reasoning_effort ?? "none"} · {evaluation.concurrency}{" "}
              concurrent · {evaluation.decided_count} of{" "}
              {evaluation.claim_count} claims decided
            </p>
            {evaluation.scores && (
              <dl className="facts">
                {measures.map((measure) => (
                  <div key={measure.key}>
                    <dt>{measure.label}</dt>
                    <dd>{measureValue(evaluation.scores, measure)}</dd>
                  </div>
                ))}
              </dl>
            )}
          </section>
          <ClaimResults
            claims={evaluation.claims}
            showMatches={evaluation.status === "finished"}
          />
        </>
      )}
    </>
  );
}

function ClaimResults({
  claims,
  showMatches,
}: Readonly<{ claims: ScoredClaim[]; showMatches: boolean }>) {
  return (
    <section className="panel" aria-labelledby="evaluation-claims-title">
      <h2 id="evaluation-claims-title">Claims</h2>
      <div className="table-scroll">
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Claim</th>
              <th scope="col">Handler</th>
              <th scope="col">Agent</th>
              <th scope="col">Result</th>
              <th scope="col">Reason</th>
              <th scope="col" className="num">
                Model cost
              </th>
              <th scope="col" className="num">
                Time
              </th>
            </tr>
          </thead>
          <tbody>
            {claims.map((claim) => (
              <tr key={claim.claim_id}>
                <th scope="row">
                  <Link className="mono nowrap" to={claimPage(claim.claim_id)}>
                    {claim.claim_id}
                  </Link>
                </th>
                <td>
                  <DecisionChip decision={claim.handler_decision} />{" "}
                  {money(claim.handler_payout)}
                </td>
                <td>
                  {claim.decided || showMatches ? (
                    <>
                      <DecisionChip decision={claim.agent_decision} />{" "}
                      {money(claim.agent_payout)}
                    </>
                  ) : (
                    "—"
                  )}
                </td>
                <td>
                  {claim.decided || showMatches ? (
                    <span
                      className={
                        claim.correct ? "muted" : "chip decision-decline"
                      }
                    >
                      {claimResult(claim)}
                    </span>
                  ) : (
                    "No decision"
                  )}
                </td>
                <td>{claim.reason ?? "—"}</td>
                <td className="num mono">{modelCost(claim.model_cost)}</td>
                <td className="num mono">{seconds(claim.active_seconds)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function claimResult(claim: ScoredClaim): string {
  if (!claim.decided) return "No decision · scored as referral";
  return claim.correct ? "Match" : "Miss";
}
