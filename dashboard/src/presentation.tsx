import type { ClaimStatus } from "./api";

const labels: Record<ClaimStatus, string> = {
  waiting: "Waiting",
  in_progress: "In progress",
  waiting_for_sign_off: "Waiting for sign-off",
  decided: "Decided",
};

export function Status({ value }: Readonly<{ value: ClaimStatus }>) {
  return <span className={`status status--${value}`}>{labels[value]}</span>;
}

export function LoadState({
  kind,
  name,
}: Readonly<{
  kind: "loading" | "missing" | "error";
  name: string;
}>) {
  if (kind === "loading") return <p role="status">Loading {name}…</p>;
  if (kind === "missing") return <p>{name} not found.</p>;
  return <p role="alert">Couldn’t load {name}. Refresh to try again.</p>;
}
