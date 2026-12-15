import { expect, test } from "@playwright/test";

test("the queue opens a claim and its supporting documents", async ({
  page,
}) => {
  await page.goto("/");
  await expect(
    page
      .getByRole("list", { name: "Claims", exact: true })
      .getByRole("listitem"),
  ).toHaveCount(25);
  await page.getByRole("link", { name: /CLM-1001/ }).click();
  await expect(
    page.getByRole("heading", { name: "Claim and evidence" }),
  ).toBeVisible();
  await page
    .getByText("Meridian Air cancellation notice", { exact: true })
    .click();
  await expect(page.getByText(/Flight MA 611 Rome FCO/)).toBeVisible();
});

test("the agent instructions match the backend and are read-only", async ({
  page,
  request,
}) => {
  const response = await request.get("/api/agent/instructions");
  await expect(response).toBeOK();
  const { text } = (await response.json()) as { text: string };

  await page.goto("/");
  await page.getByRole("link", { name: "Agent instructions" }).click();
  await expect(
    page.getByRole("heading", { name: "Agent instructions" }),
  ).toBeVisible();
  await expect(page.locator("pre")).toHaveText(text);
  await expect(page.getByRole("textbox")).toHaveCount(0);
  await expect(page.getByRole("button")).toHaveCount(0);
});

test("live activity leads to sign-off and one simulated payment", async ({
  page,
  request,
}) => {
  const path = "/api/claims/CLM-1003";
  const thread_id = "e2e-clm-1003";
  await page.goto("/claims/CLM-1003");
  await expect(page.getByText("Waiting", { exact: true })).toBeVisible();
  await expect(page.getByText("No activity yet.")).toBeVisible();

  await expect(
    await request.post(`${path}/start`, { data: { thread_id } }),
  ).toBeOK();
  await expect(page.getByText("In progress", { exact: true })).toBeVisible();
  await expect(page.getByText("Run started.")).toBeVisible();

  await expect(
    await request.post(`${path}/activity`, {
      data: { thread_id, step: "claim_read" },
    }),
  ).toBeOK();
  await expect(
    page.getByText("Read the claim, policy, and customer history."),
  ).toBeVisible();
  await expect(
    await request.post(`${path}/activity`, {
      data: { thread_id, step: "wording_read" },
    }),
  ).toBeOK();
  await expect(page.getByText("Read the policy wording.")).toBeVisible();

  const paymentData = { amount_cents: 125000 };
  await expect(
    await request.post(`${path}/decision`, {
      data: {
        thread_id,
        decision: {
          outcome: "approve",
          ...paymentData,
          explanation:
            "The treatment is covered. The invoice establishes eligible expenses.",
          policy_section: "7. Emergency Medical",
        },
      },
    }),
  ).toBeOK();
  await expect(
    page.getByText("Waiting for sign-off", { exact: true }),
  ).toBeVisible();
  await expect(page.getByText("Unpaid", { exact: true })).toBeVisible();
  const blocked = await request.post(`${path}/payment`, { data: paymentData });
  expect(blocked.status()).toBe(409);

  await page.getByRole("combobox", { name: "Handler" }).selectOption("HND-01");
  await page.getByRole("button", { name: "Sign off", exact: true }).click();
  await expect(page.getByText("Decided", { exact: true })).toBeVisible();
  await expect(page.getByText("Dana Whitfield", { exact: true })).toBeVisible();
  await expect(page.getByText("Simulated payment recorded.")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Sign off", exact: true }),
  ).toHaveCount(0);

  const first = await request.get(path);
  const retry = await request.post(`${path}/payment`, { data: paymentData });
  await expect(retry).toBeOK();
  const { payment } = (await first.json()) as {
    payment: { amount_cents: number; paid_at: string };
  };
  const repeated = (await retry.json()) as { payment: typeof payment };
  expect(payment.amount_cents).toBe(125000);
  expect(repeated.payment).toEqual(payment);
  await expect(page.getByText("Simulated payment recorded.")).toHaveCount(1);

  await page.reload();
  await expect(page.getByText("Dana Whitfield", { exact: true })).toBeVisible();
  await expect(
    page
      .getByRole("region", { name: "Agent decision" })
      .getByText("$1,250.00", { exact: true }),
  ).toHaveCount(2);
});
