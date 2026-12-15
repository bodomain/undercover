import { LIVE_REFRESH_MS, useResource } from "./api";
import type { QueueClaim } from "./api";
import { ClaimDetail } from "./ClaimDetail";
import { money } from "./format";
import { LoadState, Status } from "./presentation";
import "./app.css";

function Queue() {
  const queue = useResource<QueueClaim[]>("/api/claims", {
    pollMs: LIVE_REFRESH_MS,
  });
  if (queue.kind !== "ready") {
    return (
      <>
        <h1>Claims queue</h1>
        <LoadState kind={queue.kind} name="the claims queue" />
      </>
    );
  }

  return (
    <>
      <header className="queue-heading">
        <h1>Claims queue</h1>
        <p className="muted">
          {queue.data.length} {queue.data.length === 1 ? "claim" : "claims"}
        </p>
      </header>
      {queue.data.length ? (
        <section className="queue-panel" aria-label="Claims in queue order">
          <div className="queue-cells queue-labels" aria-hidden="true">
            <span>Claim</span>
            <span>Summary</span>
            <span>Status</span>
            <span>Amount claimed</span>
          </div>
          <ul className="queue-list" aria-label="Claims">
            {queue.data.map((claim) => (
              <li key={claim.claim_id}>
                <a
                  className="queue-cells queue-row"
                  href={`/claims/${claim.claim_id}`}
                >
                  <span className="identifier">{claim.claim_id}</span>
                  <span className="queue-summary">{claim.summary}</span>
                  <Status value={claim.status} />
                  <span className="money">{money(claim.amount_claimed)}</span>
                </a>
              </li>
            ))}
          </ul>
        </section>
      ) : (
        <p className="panel">No claims in the queue.</p>
      )}
    </>
  );
}

function Instructions() {
  const instructions = useResource<{ text: string }>("/api/agent/instructions");

  return (
    <>
      <h1>Agent instructions</h1>
      {instructions.kind === "ready" ? (
        <section
          className="panel instructions"
          aria-label="System instructions"
        >
          <pre>{instructions.data.text}</pre>
        </section>
      ) : (
        <LoadState kind={instructions.kind} name="the agent instructions" />
      )}
    </>
  );
}

export function App() {
  const path = window.location.pathname;
  const claimId = /^\/claims\/([^/]+)\/?$/.exec(path)?.[1];
  const instructions = path === "/instructions";
  let view = <Queue />;
  if (instructions) view = <Instructions />;
  if (claimId) view = <ClaimDetail key={claimId} claimId={claimId} />;

  return (
    <>
      <header className="masthead">
        <div className="shell masthead-inner">
          <a className="wordmark" href="/" aria-label="UnderCover home">
            <span className="mark" aria-hidden="true">
              U
            </span>
            <span>
              UnderCover <small>Travel Insurance</small>
            </span>
          </a>
          <nav aria-label="Primary">
            <a href="/" aria-current={instructions ? undefined : "page"}>
              Claims queue
            </a>
            <a
              href="/instructions"
              aria-current={instructions ? "page" : undefined}
            >
              Agent instructions
            </a>
          </nav>
        </div>
      </header>
      <main className="shell main">{view}</main>
    </>
  );
}
