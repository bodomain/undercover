import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Claim, QueueClaim } from "./api";

const queue: QueueClaim[] = [
  {
    claim_id: "CLM-1001",
    summary: "Cancelled flight",
    status: "waiting",
    amount_claimed: 420,
  },
  {
    claim_id: "CLM-1002",
    summary: "Delayed bag",
    status: "in_progress",
    amount_claimed: 22.5,
  },
  {
    claim_id: "CLM-1003",
    summary: "Medical visit",
    status: "waiting_for_sign_off",
    amount_claimed: 1250,
  },
  {
    claim_id: "CLM-1004",
    summary: "Lost bag",
    status: "decided",
    amount_claimed: 100,
  },
];

const claim: Claim = {
  ...queue[0],
  status: "decided",
  claim_type: "trip_delay",
  policy_id: "POL-2001",
  submitted_on: "2026-06-24",
  incident_date: "2026-06-18",
  incident_location: "Rome, Italy",
  story: "I stayed at a hotel after the flight was canceled.",
  items: [
    { description: "Airport hotel", category: "accommodation", amount: 245 },
  ],
  documents: [
    {
      name: "Hotel receipt",
      type: "receipt",
      content: "Fiumicino hotel expense",
    },
  ],
  customer_id: "CUS-3001",
  customer_name: "Maya Patel",
  previous_claims: [
    {
      claim_id: "CLM-0412",
      claim_type: "baggage_delay",
      filed_on: "2024-08-19",
      incident_date: "2024-08-09",
      outcome: "approved",
      summary: "Checked bag arrived late",
      amount_paid: 140,
    },
  ],
  policy: {
    purchased_on: "2026-04-22",
    sold_through: "Meridian Air checkout",
    travelers: ["Maya Patel"],
    status: "active",
    trip: {
      destination: "Rome, Italy",
      departs_on: "2026-06-10",
      returns_on: "2026-06-18",
      trip_cost: 3100,
    },
  },
  plan: {
    name: "UnderCover Premium",
    deductible: 50,
    trip_cancellation_max: 5000,
    trip_delay_waiting_hours: 6,
    trip_delay_max: 800,
    baggage_delay_waiting_hours: 12,
    baggage_delay_max: 300,
    baggage_max: 1500,
    per_item_limit: 300,
    passport_max: 250,
    emergency_medical_max: 100000,
  },
  add_ons: [
    {
      add_on: "electronics_plus",
      name: "Electronics Plus",
      effect: "Increases the limit.",
      electronics_per_item_limit: 1200,
    },
  ],
  decision: {
    outcome: "approve",
    explanation:
      "The overnight delay is covered. The receipts support the claim.",
    policy_section: "3. Trip Delay",
    approved_amount_cents: 42000,
  },
  payment: { amount_cents: 42000, paid_at: "2026-06-24T12:00:00Z" },
  sign_off: { handler_id: "HND-01", name: "Dana Whitfield" },
};

function visit(path: string) {
  window.history.replaceState(null, "", path);
  return render(<App />);
}

function respond(data: unknown, status = 200) {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(Response.json(data, { status })),
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

it("shows loading followed by the queue and all four workflow labels", async () => {
  respond(queue);
  visit("/");
  expect(screen.getByRole("status").textContent).toContain("Loading");
  const list = await screen.findByRole("list", { name: "Claims" });
  expect(within(list).getAllByRole("listitem")).toHaveLength(4);
  for (const label of [
    "Waiting",
    "In progress",
    "Waiting for sign-off",
    "Decided",
  ]) {
    expect(within(list).getByText(label)).toBeDefined();
  }
  expect(within(list).getByText("$1,250.00")).toBeDefined();
  expect(
    within(list)
      .getByRole("link", { name: /CLM-1001/ })
      .getAttribute("href"),
  ).toBe("/claims/CLM-1001");
});

it("shows an empty queue", async () => {
  respond([]);
  visit("/");
  expect(await screen.findByText("No claims in the queue.")).toBeDefined();
});

it("reports a request failure", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  visit("/");
  expect((await screen.findByRole("alert")).textContent).toContain(
    "Couldn’t load",
  );
});

it("shows when a claim does not exist", async () => {
  respond({ message: "missing" }, 404);
  visit("/claims/CLM-0000");
  expect(await screen.findByText("Claim not found.")).toBeDefined();
});

it("shows evidence, plan, history, decision, and separate payment amounts", async () => {
  respond(claim);
  visit("/claims/CLM-1001");
  expect(
    await screen.findByRole("heading", { name: "Cancelled flight" }),
  ).toBeDefined();
  const decision = screen.getByRole("region", { name: "Agent decision" });
  expect(within(decision).getByText("Approved")).toBeDefined();
  expect(within(decision).getByText("Approved payout")).toBeDefined();
  expect(within(decision).getByText("Simulated payment")).toBeDefined();
  expect(within(decision).getByText(/Policy section 3/)).toBeDefined();
  expect(within(decision).getByText("Dana Whitfield")).toBeDefined();
  expect(within(decision).getAllByText("$420.00")).toHaveLength(2);
  expect(screen.getByText("Airport hotel")).toBeDefined();
  fireEvent.click(screen.getByText("Hotel receipt"));
  expect(screen.getByText("Fiumicino hotel expense")).toBeDefined();
  expect(screen.getByText("UnderCover Premium")).toBeDefined();
  expect(screen.getByText("6 hours")).toBeDefined();
  expect(screen.getByText("$1,200.00 per item")).toBeDefined();
  expect(screen.getByText("Checked bag arrived late")).toBeDefined();
});

it("shows when a claim has no decision, documents, add-ons or history", async () => {
  respond({
    ...claim,
    status: "waiting",
    decision: null,
    documents: [],
    add_ons: [],
    previous_claims: [],
  });
  visit("/claims/CLM-1001");
  expect(await screen.findByText("No decision recorded.")).toBeDefined();
  expect(screen.getByText("No supporting documents.")).toBeDefined();
  expect(screen.getByText("No add-ons.")).toBeDefined();
  expect(screen.getByText("No previous claims.")).toBeDefined();
});

it("shows the backend instructions as read-only text", async () => {
  respond({ text: "Decide one claim." });
  visit("/instructions");
  expect(await screen.findByText("Decide one claim.")).toBeDefined();
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.queryByRole("button")).toBeNull();
});
