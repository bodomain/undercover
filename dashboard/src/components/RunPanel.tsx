import { Link } from "react-router";
import { api, type Run } from "../api";
import { modelCost, seconds, time } from "../format";
import { claimPage } from "../paths";
import { REFRESH_MS, useLoad } from "../useLoad";
import { RunChip, StatusChip } from "./Chips";
import { Message } from "./Message";
import { RunForm } from "./RunForm";

export function RunPanel() {
  const { data: run, error, reload } = useLoad(api.getLatestRun, REFRESH_MS);

  return (
    <section className="panel run" aria-labelledby="run-title">
      <div className="run-heading">
        <h2 id="run-title">Dispatch</h2>
        {run && <RunChip status={run.status} />}
      </div>
      <RunForm
        action="Start dispatch"
        start={api.startDispatch}
        onAccepted={reload}
        busy={run?.status === "running"}
      />
      {error && <Message error={error} />}
      {run === null && <p className="muted">No dispatch yet.</p>}
      {run && <RunDetails run={run} />}
    </section>
  );
}

function RunDetails({ run }: Readonly<{ run: Run }>) {
  return (
    <>
      <p className="muted small">
        Started at {time(run.started_at)} with {run.concurrency}{" "}
        {run.concurrency === 1 ? "claim agent" : "claim agents"}
        {run.finished_at && `, ended at ${time(run.finished_at)}`}
      </p>
      <dl className="facts">
        <div>
          <dt>Estimated model cost</dt>
          <dd>{modelCost(run.model_cost)}</dd>
        </div>
        <div>
          <dt>Elapsed time</dt>
          <dd>{seconds(run.seconds)}</dd>
        </div>
      </dl>
      {run.claims.length > 0 ? (
        <ul className="run-claims">
          {run.claims.map((claim) => (
            <li key={claim.claim_id}>
              <Link className="mono" to={claimPage(claim.claim_id)}>
                {claim.claim_id}
              </Link>
              <StatusChip status={claim.status} />
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">No claims to work.</p>
      )}
      {run.summary && (
        <>
          <h3>Summary for the handlers</h3>
          <p className="summary">{run.summary}</p>
        </>
      )}
    </>
  );
}
