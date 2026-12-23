import { act, cleanup, fireEvent, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Run } from "./api";
import {
  type Routes,
  Refusal,
  summary as claimSummary,
  panel,
  renderAt,
  stubApi,
} from "./testing";
import { REFRESH_MS } from "./useLoad";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const running: Run = {
  run_id: "run-1",
  concurrency: 3,
  status: "running",
  started_at: "2026-09-29T17:02:13+00:00",
  finished_at: null,
  evaluation_set: null,
  tiny: false,
  model: "gpt-6-luna",
  reasoning_effort: "low",
  model_cost: 0.02,
  active_seconds: 24,
  seconds: 10,
  summary: null,
  claims: [
    {
      claim_id: "CLM-1001",
      status: "in_progress",
      decision: null,
      payout: null,
      payment_due: false,
      reason: null,
      model_cost: 0.02,
      active_seconds: 24,
    },
  ],
};

function showQueue(run: Run | null, start?: object) {
  const routes: Routes = {
    "GET /api/claims": [claimSummary],
    "GET /api/runs/latest": run,
    "POST /api/dispatches": start ?? { status: "accepted" },
  };
  stubApi(routes);
  renderAt("/");
  return routes;
}

it("starts a dispatch with the default concurrency", async () => {
  showQueue(null);
  const dispatch = await panel("Dispatch");
  expect(await dispatch.findByText("No dispatch yet.")).toBeDefined();
  const concurrency = dispatch.getByRole<HTMLInputElement>("spinbutton");
  expect(concurrency.value).toBe("3");
  fireEvent.click(dispatch.getByRole("button", { name: "Start dispatch" }));
  expect((await dispatch.findByRole("status")).textContent).toBe(
    "Start accepted.",
  );
});

it("shows a clear service error", async () => {
  showQueue(null, new Refusal(503, "Start the agent service."));
  const dispatch = await panel("Dispatch");
  fireEvent.click(dispatch.getByRole("button", { name: "Start dispatch" }));
  expect((await dispatch.findByRole("alert")).textContent).toBe(
    "Start the agent service.",
  );
});

it("shows claim progress, totals and the finished summary as the run updates", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const routes = showQueue(running);
  const dispatch = await panel("Dispatch");
  expect(await dispatch.findByText("Running")).toBeDefined();
  expect(dispatch.getByRole<HTMLButtonElement>("button").disabled).toBe(true);
  const item = dispatch.getByRole("listitem");
  expect(within(item).getByRole("link").getAttribute("href")).toBe(
    "/claims/CLM-1001",
  );
  expect(within(item).getByText("In progress")).toBeDefined();
  expect(dispatch.getByText("$0.02")).toBeDefined();
  expect(dispatch.getByText("10.0 s")).toBeDefined();

  routes["GET /api/runs/latest"] = {
    ...running,
    status: "finished",
    finished_at: "2026-09-29T17:05:40+00:00",
    summary: "1 approved, 0 declined, 0 referred.",
  };
  await act(() => vi.advanceTimersByTimeAsync(REFRESH_MS));
  expect(dispatch.getByText("Finished")).toBeDefined();
  expect(
    dispatch.getByText("1 approved, 0 declined, 0 referred."),
  ).toBeDefined();
});
