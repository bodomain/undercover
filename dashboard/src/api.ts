import { useEffect, useState } from "react";

export type ClaimStatus =
  "waiting" | "in_progress" | "waiting_for_sign_off" | "decided";

export interface QueueClaim {
  claim_id: string;
  summary: string;
  amount_claimed: number;
  status: ClaimStatus;
}

export interface Decision {
  outcome: "approve" | "decline" | "refer";
  explanation: string;
  policy_section: string;
  approved_amount_cents: number | null;
}

export interface Claim extends QueueClaim {
  policy_id: string;
  claim_type: string;
  submitted_on: string;
  incident_date: string;
  incident_location: string;
  story: string;
  items: { description: string; category: string; amount: number }[];
  documents: { name: string; type: string; content: string }[];
  customer_id: string;
  customer_name: string;
  previous_claims: {
    claim_id: string;
    claim_type: string;
    filed_on: string;
    incident_date: string;
    summary: string;
    outcome: string;
    amount_paid: number;
  }[];
  policy: {
    purchased_on: string;
    sold_through: string;
    travelers: string[];
    status: string;
    trip: {
      destination: string;
      departs_on: string;
      returns_on: string;
      trip_cost: number;
    };
  };
  plan: {
    name: string;
    deductible: number;
    trip_cancellation_max: number;
    trip_delay_waiting_hours: number;
    trip_delay_max: number;
    baggage_delay_waiting_hours: number;
    baggage_delay_max: number;
    baggage_max: number;
    per_item_limit: number;
    passport_max: number;
    emergency_medical_max: number;
  };
  add_ons: {
    add_on: string;
    name: string;
    effect: string;
    electronics_per_item_limit?: number;
  }[];
  decision: Decision | null;
  sign_off: { handler_id: string; name: string } | null;
  payment: { amount_cents: number; paid_at: string } | null;
}

type Resource<T> =
  | { kind: "loading" }
  | { kind: "missing" }
  | { kind: "error" }
  | { kind: "ready"; data: T };

export function useResource<T>(path: string): Resource<T> {
  const [resource, setResource] = useState<Resource<T>>({ kind: "loading" });

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;

    async function load() {
      try {
        const response = await fetch(path, { signal });
        if (response.ok) {
          const data = (await response.json()) as T;
          if (!signal.aborted) setResource({ kind: "ready", data });
        } else if (!signal.aborted) {
          setResource({ kind: response.status === 404 ? "missing" : "error" });
        }
      } catch {
        if (!signal.aborted) setResource({ kind: "error" });
      }
    }

    void load();
    return () => {
      controller.abort();
    };
  }, [path]);

  return resource;
}
