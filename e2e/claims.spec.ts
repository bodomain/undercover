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
