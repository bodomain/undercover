import type { Claim, QueueClaim } from "./api";

export const queue: QueueClaim[] = [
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

export const claim: Claim = {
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
