import { cleanup, fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Evaluation } from "./api";
import { renderAt, stubApi } from "./testing";

const evaluation: Evaluation = {
  run_id: "eval-1",
  status: "finished",
  concurrency: 3,
  evaluation_set: "evaluation",
  tiny: true,
  model: "gpt-6-luna",
  reasoning_effort: "low",
  started_at: "2026-12-23T09:00:00Z",
  finished_at: "2026-12-23T09:00:12Z",
  claim_count: 1,
  decided_count: 0,
  scores: {
    decision_accuracy: 0,
    accuracy: 0,
    cost_of_mistakes: 50,
    straight_through: 0,
    model_cost_per_claim: 0.0007,
    seconds_per_claim: 14,
    seconds: 12,
  },
  claims: [
    {
      claim_id: "EVAL-example",
      status: "left_for_handler",
      agent_decision: "refer",
      agent_payout: 0,
      handler_decision: "approve",
      handler_payout: 100,
      correct: false,
      mistake_cost: 50,
      model_cost: 0.0007,
      active_seconds: 14,
      decided: false,
      reason: null,
    },
  ],
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows evaluation scores and opens the claim comparison", async () => {
  stubApi({
    "GET /api/evaluations": [evaluation],
    "GET /api/evaluations/eval-1": evaluation,
  });
  renderAt("/scoreboard");
  expect(await screen.findByText("$0.0007")).toBeDefined();
  fireEvent.click(screen.getByRole("link", { name: "Evaluation set · Tiny" }));
  expect(
    await screen.findByText("No decision · scored as referral"),
  ).toBeDefined();
  expect(
    screen.getByRole("link", { name: "EVAL-example" }).getAttribute("href"),
  ).toBe("/claims/EVAL-example");
});

it("shows partial claims and unavailable scores for a stopped evaluation", async () => {
  stubApi({
    "GET /api/evaluations/eval-1": {
      ...evaluation,
      status: "stopped",
      scores: null,
    },
  });
  renderAt("/scoreboard/eval-1");
  expect(await screen.findByText("Stopped")).toBeDefined();
  expect(screen.queryByText("Decision accuracy")).toBeNull();
  expect(screen.getByText("No decision")).toBeDefined();
});
