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

  const multilineTitle = "S10 multiline\nworkspace";
  const created = await request.post("/api/v1/spaces", {
    data: { title: multilineTitle, template: "custom" },
  });
  expect(created.status()).toBe(201);
  const multilineId = (await created.json()).id as string;
  await page.reload();
  const multilineRow = page.locator(".space-row").filter({ hasText: "S10 multiline" });
  await expect(multilineRow).toHaveCount(1);
  await multilineRow.getByRole("button", { name: /Delete S10 multiline/ }).click();
  await dialog.getByLabel("Type the workspace title to confirm").fill(multilineTitle);
  await expect(confirm).toBeEnabled();
  await confirm.click();
  await expect(dialog).toBeHidden();
  await expect(page.locator(".space-row").filter({ hasText: "S10 multiline" })).toHaveCount(0);
  const multilineMissing = await request.get(`/api/v1/spaces/${multilineId}`);
  expect(multilineMissing.status()).toBe(404);

  const crlfTitle = "S10 crlf\r\nworkspace";
  const crlfCreated = await request.post("/api/v1/spaces", {
    data: { title: crlfTitle, template: "custom" },
  });
  expect(crlfCreated.status()).toBe(201);
  const crlfId = (await crlfCreated.json()).id as string;
  await page.reload();
  const crlfRow = page.locator(".space-row").filter({ hasText: "S10 crlf" });
  await expect(crlfRow).toHaveCount(1);
  await crlfRow.getByRole("button", { name: /Delete S10 crlf/ }).click();
  await dialog.getByLabel("Type the workspace title to confirm").fill("S10 crlf\nworkspace");
  await expect(confirm).toBeEnabled();
  await confirm.click();
  await expect(dialog).toBeHidden();
  await expect(page.locator(".space-row").filter({ hasText: "S10 crlf" })).toHaveCount(0);
  const crlfMissing = await request.get(`/api/v1/spaces/${crlfId}`);
  expect(crlfMissing.status()).toBe(404);
  expect(consoleErrors).toEqual([]);
});

test("a pending workspace delete cannot be dismissed or retargeted by Escape", async ({ page, request }) => {
  const title = `S10 pending delete ${Date.now()}`;
  const created = await request.post("/api/v1/spaces", {
    data: { title, template: "custom" },
  });
  expect(created.status()).toBe(201);
  const spaceId = (await created.json()).id as string;
  const consoleErrors = watchConsole(page);
  let releaseDelete: (() => void) | null = null;
  let signalStarted: (() => void) | null = null;
  const started = new Promise<void>((resolve) => {
    signalStarted = resolve;
  });
  await page.route("**/api/v1/spaces/*", async (route) => {
    if (route.request().method() !== "DELETE") {
      await route.continue();
      return;
    }
    signalStarted?.();
    await new Promise<void>((resolve) => {
      releaseDelete = resolve;
    });
    await route.continue();
  });
  await page.goto("/");
  const row = page.locator(".space-row").filter({ hasText: title });
  await expect(row).toHaveCount(1);
  await row.getByRole("button", { name: `Delete ${title}` }).click();
  const dialog = page.getByRole("dialog", { name: "Delete workspace" });
  await dialog.getByLabel("Type the workspace title to confirm").fill(title);
  await dialog.getByRole("button", { name: "Delete workspace" }).click();
  await started;
  await page.keyboard.press("Escape");
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Close dialog" }).click();
  await expect(dialog).toBeVisible();
  releaseDelete?.();
  await expect(dialog).toBeHidden({ timeout: 15_000 });
  await expect(page.locator(".space-row").filter({ hasText: title })).toHaveCount(0);
  const missing = await request.get(`/api/v1/spaces/${spaceId}`);
  expect(missing.status()).toBe(404);
  expect(consoleErrors).toEqual([]);
});
