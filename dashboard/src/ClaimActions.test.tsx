import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Claim } from "./api";
import { claim } from "./fixtures.test-data";

const pending: Claim = {
  ...claim,
  status: "waiting_for_sign_off",
  decision: {
    outcome: "approve",
    explanation: "The expenses are covered. The receipts show $1,250 in costs.",
    policy_section: "3. Trip Delay",
    approved_amount_cents: 125000,
  },
  payment: null,
  sign_off: null,
};
const handler = { handler_id: "HND-01", name: "Dana Whitfield" };
const finished: Claim = {
  ...pending,
  status: "decided",
  payment: { amount_cents: 125000, paid_at: "2026-06-24T12:00:00Z" },
  sign_off: handler,
};
const steps = [
  {
    id: 1,
    thread_id: "old",
    message: "Run for the first claim.",
    occurred_at: "2026-06-24T12:00:00Z",
  },
];

function deferredResponse() {
  const request: { resolve?: (response: Response) => void } = {};
  const promise = new Promise<Response>((resolve) => {
    request.resolve = resolve;
  });
  return { request, promise };
}

function claimPage() {
  window.history.replaceState(null, "", "/claims/CLM-1001");
  return render(<App />);
}

function backendMock(read: () => Claim, write: () => Promise<Response>) {
  return vi.fn((path: string) => {
    if (path.endsWith("/sign-off")) return write();
    if (path.endsWith("/activity"))
      return Promise.resolve(Response.json(steps));
    if (path === "/api/handlers")
      return Promise.resolve(Response.json([handler]));
    return Promise.resolve(Response.json(read()));
  });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

it("submits one sign-off with the chosen handler and refreshes the claim", async () => {
  const { request, promise } = deferredResponse();
  let current = pending;
  const fetch = backendMock(
    () => current,
    () => promise,
  );
  vi.stubGlobal("fetch", fetch);
  claimPage();

  const select = await screen.findByRole("combobox", { name: "Handler" });
  const button = screen.getByRole<HTMLButtonElement>("button", {
    name: "Sign off",
  });
  expect(button.disabled).toBe(true);
  expect(screen.getByText("Unpaid")).toBeDefined();
  fireEvent.change(select, { target: { value: handler.handler_id } });
  fireEvent.click(button);
  expect(button.disabled).toBe(true);
  fireEvent.click(button);
  const target = "/api/claims/CLM-1001/sign-off";
  expect(fetch.mock.calls.filter(([path]) => path === target)).toHaveLength(1);
  expect(fetch).toHaveBeenCalledWith(
    target,
    expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ handler_id: "HND-01" }),
    }),
  );

  current = finished;
  request.resolve?.(Response.json(finished));
  expect(await screen.findByText("Signed off by")).toBeDefined();
  expect(screen.getByText(handler.name)).toBeDefined();
  expect(screen.queryByRole("button", { name: /sign/i })).toBeNull();
});

it.each([
  [409, "The claim changed. Review its current status."],
  [500, "Couldn’t sign off. Try again."],
])(
  "handles failed sign-off HTTP %i without displaying a payment",
  async (status, message) => {
    const fetch = backendMock(
      () => pending,
      () =>
        Promise.resolve(
          Response.json({ detail: "sign-off failed" }, { status }),
        ),
    );
    vi.stubGlobal("fetch", fetch);
    claimPage();
    fireEvent.change(await screen.findByRole("combobox", { name: "Handler" }), {
      target: { value: handler.handler_id },
    });
    fireEvent.click(screen.getByRole("button", { name: "Sign off" }));
    expect((await screen.findByRole("alert")).textContent).toBe(message);
    expect(screen.getByText("Unpaid")).toBeDefined();
    expect(screen.queryByText("Signed off by")).toBeNull();
  },
);

it("ignores activity from a claim after navigating to another claim", async () => {
  const { request, promise } = deferredResponse();
  const next = { ...claim, claim_id: "CLM-1002", summary: "Other claim" };
  const fetch = vi.fn((path: string) => {
    if (path === "/api/claims/CLM-1001/activity") return promise;
    if (path === "/api/claims/CLM-1002/activity") {
      return Promise.resolve(
        Response.json([{ ...steps[0], message: "Second claim only." }]),
      );
    }
    return Promise.resolve(
      Response.json(path.endsWith("CLM-1001") ? claim : next),
    );
  });
  vi.stubGlobal("fetch", fetch);
  const view = claimPage();
  expect(
    await screen.findByRole("heading", { name: "Agent activity" }),
  ).toBeDefined();

  window.history.replaceState(null, "", "/claims/CLM-1002");
  view.rerender(<App />);
  expect(await screen.findByText("Second claim only.")).toBeDefined();
  await act(async () => {
    request.resolve?.(Response.json(steps));
    await promise;
  });
  expect(screen.queryByText("Run for the first claim.")).toBeNull();
  expect(screen.getByText("Second claim only.")).toBeDefined();
  expect(screen.queryByRole("button", { name: /sign/i })).toBeNull();
});
