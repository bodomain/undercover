import { type SubmitEvent, type ReactNode, useState } from "react";

export function RunForm({
  children,
  busy = false,
  action,
  start,
  onAccepted,
}: Readonly<{
  children?: ReactNode;
  busy?: boolean;
  action: string;
  start: (concurrency: number) => Promise<unknown>;
  onAccepted: () => void;
}>) {
  const [concurrency, setConcurrency] = useState("3");
  const [submitting, setSubmitting] = useState(false);
  const [accepted, setAccepted] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setError("");
    setAccepted(false);
    try {
      await start(Number(concurrency));
      setAccepted(true);
      onAccepted();
    } catch (failure) {
      setError(
        failure instanceof Error ? failure.message : "The request failed",
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <>
      <form
        className="run-form"
        onSubmit={(event) => {
          void submit(event);
        }}
      >
        {children}
        <label>
          Claim agents at once
          <input
            type="number"
            min={1}
            max={25}
            required
            value={concurrency}
            onChange={(event) => {
              setConcurrency(event.target.value);
            }}
          />
        </label>
        <button disabled={busy || submitting} type="submit">
          {submitting ? "Starting…" : action}
        </button>
      </form>
      {error && <p role="alert">{error}</p>}
      {accepted && <p role="status">Start accepted.</p>}
    </>
  );
}
