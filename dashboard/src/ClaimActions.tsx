import { useState } from "react";
import type { SubmitEvent } from "react";
import { LIVE_REFRESH_MS, useResource } from "./api";
import type { ActivityStep, Handler } from "./api";
import { LoadState } from "./presentation";

const timestamp = new Intl.DateTimeFormat("en-US", {
  dateStyle: "medium",
  timeStyle: "short",
});

export function ActivityPanel({ claimId }: Readonly<{ claimId: string }>) {
  const activity = useResource<ActivityStep[]>(
    `/api/claims/${encodeURIComponent(claimId)}/activity`,
    { pollMs: LIVE_REFRESH_MS },
  );

  return (
    <section className="panel" aria-labelledby="activity">
      <h2 id="activity">Agent activity</h2>
      {activity.kind === "ready" ? (
        <ol className="activity-list" aria-live="polite">
          {activity.data.map((step) => (
            <li key={step.id}>
              <time dateTime={step.occurred_at}>
                {timestamp.format(new Date(step.occurred_at))}
              </time>
              <span>{step.message}</span>
            </li>
          ))}
          {!activity.data.length && <li className="muted">No activity yet.</li>}
        </ol>
      ) : (
        <LoadState kind={activity.kind} name="agent activity" />
      )}
    </section>
  );
}

type Submission = "idle" | "saving" | "complete" | "stale" | "failed";

export function SignOff({
  claimId,
  onChange,
}: Readonly<{ claimId: string; onChange: () => void }>) {
  const handlers = useResource<Handler[]>("/api/handlers");
  const [handlerId, setHandlerId] = useState("");
  const [submission, setSubmission] = useState<Submission>("idle");

  async function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!handlerId || submission === "saving" || submission === "complete")
      return;
    setSubmission("saving");
    try {
      const response = await fetch(
        `/api/claims/${encodeURIComponent(claimId)}/sign-off`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ handler_id: handlerId }),
        },
      );
      if (response.ok) {
        setSubmission("complete");
        onChange();
      } else if (response.status === 409) {
        setSubmission("stale");
        onChange();
      } else {
        setSubmission("failed");
      }
    } catch {
      setSubmission("failed");
    }
  }

  if (handlers.kind !== "ready") {
    return <LoadState kind={handlers.kind} name="eligible handlers" />;
  }
  if (!handlers.data.length) return <p>No eligible handlers.</p>;

  const busy = submission === "saving" || submission === "complete";
  return (
    <form
      className="sign-off"
      onSubmit={(event) => {
        void submit(event);
      }}
    >
      <label htmlFor="handler">Handler</label>
      <div className="sign-off-fields">
        <select
          id="handler"
          value={handlerId}
          onChange={(event) => {
            setHandlerId(event.target.value);
          }}
          disabled={busy}
          required
        >
          <option value="">Select a handler</option>
          {handlers.data.map((handler) => (
            <option key={handler.handler_id} value={handler.handler_id}>
              {handler.name}
            </option>
          ))}
        </select>
        <button type="submit" disabled={!handlerId || busy}>
          {busy ? "Signing off…" : "Sign off"}
        </button>
      </div>
      {submission === "stale" && (
        <p role="alert">The claim changed. Review its current status.</p>
      )}
      {submission === "failed" && (
        <p role="alert">Couldn’t sign off. Try again.</p>
      )}
    </form>
  );
}
