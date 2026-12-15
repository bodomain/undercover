import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { claim, queue } from "./fixtures.test-data";

function visit(path: string) {
  window.history.replaceState(null, "", path);
  return render(<App />);
}

function respond(data: unknown, status = 200) {
  vi.stubGlobal(
    "fetch",
    vi.fn((path: string) =>
      Promise.resolve(
        path.endsWith("/activity")
          ? Response.json([])
          : Response.json(data, { status }),
      ),
    ),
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
