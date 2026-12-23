import { expect, test } from "@playwright/test";
import { post } from "./api";

test("the scoreboard starts an evaluation and links to isolated claim results", async ({
  page,
  request,
}) => {
  const queueClaimIds = async () => {
    const response = await request.get("/api/claims");
    const claims = (await response.json()) as { claim_id: string }[];
    return claims.map((claim) => claim.claim_id);
  };
  const liveClaims = await queueClaimIds();

  await page.goto("/");
  await page.getByRole("link", { name: "Scoreboard" }).click();
  await page.getByLabel("Claim set").selectOption("held_out");
  await page.getByLabel("Claims to work").selectOption("tiny");
  await page.getByRole("spinbutton").fill("5");
  await page.getByRole("button", { name: "Start evaluation" }).click();
  await expect(page.getByRole("status")).toHaveText("Start accepted.");
  await expect
    .poll(async () => {
      const response = await request.get("http://127.0.0.1:8003/starts");
      return (await response.json()) as object[];
    })
    .toContainEqual({
      path: "/api/evaluations",
      concurrency: 5,
      evaluation_set: "held_out",
      tiny: true,
    });

  const created = await post(request, "/api/runs", {
    concurrency: 5,
    evaluation_set: "held_out",
    tiny: true,
    model: "gpt-6-luna",
    reasoning_effort: "low",
  });
  const run = (await created.json()) as {
    run_id: string;
    claims: { claim_id: string }[];
  };
  const copy = run.claims[0].claim_id;
  await post(request, `/api/claims/${copy}/start`, { thread_id: "eval-e2e" });
  await post(request, `/api/claims/${copy}/decision`, {
    decision: "approve",
    payout: 123456,
    section: "Section 5",
    reason: "Evaluation fixture approval.",
  });
  await post(request, `/api/runs/${run.run_id}/finish`, {
    status: "finished",
  });

  await expect(page.getByText("Finished")).toBeVisible();
  for (const measure of [
    "Decision accuracy",
    "Accuracy",
    "Cost of mistakes",
    "Straight-through rate",
    "Model cost per claim",
    "Time per claim",
    "Run time",
  ]) {
    await expect(
      page.getByRole("columnheader", { name: measure, exact: true }),
    ).toBeVisible();
  }
  const scored = page
    .getByRole("row")
    .filter({ hasText: "Held-out set · Tiny" });
  await expect(scored.getByRole("cell").nth(4)).toHaveText("20%");
  await expect(scored.getByText("gpt-6-luna · low · N=5")).toBeVisible();
  const newer = await post(request, "/api/runs", {
    concurrency: 2,
    evaluation_set: "evaluation",
    tiny: true,
    model: "gpt-6-luna",
    reasoning_effort: "low",
  });
  const newerRun = (await newer.json()) as { run_id: string };
  await post(request, `/api/runs/${newerRun.run_id}/finish`, {
    status: "finished",
  });
  const runs = page.getByRole("region", { name: "Evaluations" });
  await expect(runs.getByRole("row").nth(1)).toContainText(
    "Evaluation set · Tiny",
  );
  await expect(runs.getByRole("row").nth(2)).toContainText(
    "Held-out set · Tiny",
  );
  await page.getByRole("link", { name: "Held-out set · Tiny" }).click();
  const outcome = page.getByRole("row").filter({ hasText: copy });
  await expect(outcome.getByText("Evaluation fixture approval.")).toBeVisible();
  await expect(outcome.getByText("Miss", { exact: true })).toBeVisible();
  await expect(outcome.getByRole("cell").nth(0)).toContainText(
    /Approved|Declined|Referred/,
  );
  await expect(outcome.getByRole("cell").nth(1)).toContainText("$123,456.00");
  await outcome.getByRole("link", { name: copy }).click();
  await expect(
    page.getByText("Held for sign-off in this evaluation."),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Sign off" })).toHaveCount(0);
  expect(await queueClaimIds()).toEqual(liveClaims);
});
