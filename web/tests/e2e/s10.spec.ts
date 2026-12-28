import { expect, test } from "@playwright/test";
import { watchConsole } from "./support";

test.describe.configure({ mode: "serial" });

test("workspace deletion requires the exact title and removes the workspace", async ({ page, request }) => {
  const title = `S10 delete ${Date.now()}`;
  const consoleErrors = watchConsole(page);
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Personal spaces", exact: true })).toBeVisible();
  await page.getByLabel("Workspace title").fill(title);
  await page.getByRole("form", { name: "Create a space" }).getByRole("button", { name: "Create a space" }).click();
  await page.waitForURL(/\/spaces\/[0-9a-f-]+\/materials$/);
  const match = page.url().match(/\/spaces\/([0-9a-f-]+)\/materials/);
  expect(match).not.toBeNull();
  const spaceId = match![1];

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Personal spaces", exact: true })).toBeVisible();
  const row = page.locator(".space-row").filter({ hasText: title });
  await expect(row).toHaveCount(1);
  await row.getByRole("button", { name: `Delete ${title}` }).click();
  const dialog = page.getByRole("dialog", { name: "Delete workspace" });
  await expect(dialog).toBeVisible();
  const confirm = dialog.getByRole("button", { name: "Delete workspace" });
  await expect(confirm).toBeDisabled();
  await dialog.getByLabel("Type the workspace title to confirm").fill("wrong title");
  await expect(confirm).toBeDisabled();
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toBeHidden();
  await expect(row).toHaveCount(1);

  await row.getByRole("button", { name: `Delete ${title}` }).click();
  await dialog.getByLabel("Type the workspace title to confirm").fill(title);
  await expect(confirm).toBeEnabled();
  await confirm.click();
  await expect(dialog).toBeHidden();
  await expect(page.locator(".space-row").filter({ hasText: title })).toHaveCount(0);
  const missing = await request.get(`/api/v1/spaces/${spaceId}`);
  expect(missing.status()).toBe(404);
  expect((await missing.json()).code).toBe("workspace_not_found");
  expect(consoleErrors).toEqual([]);
});
