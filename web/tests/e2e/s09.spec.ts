import { expect, test, type Page } from "@playwright/test";
import {
  artifactPath,
  expectNoHorizontalOverflow,
  expectedShare,
  loadExpectations,
  loadFixture,
  profileStatusLabel,
  screenshot,
  seedManualFixture,
  watchConsole,
} from "./support";

test.describe.configure({ mode: "serial" });

let workspaceId = "";
let reportOneId = "";
let reportTwoId = "";
let manualSpaceId = "";
let manualReportId = "";

const CUSTOM_VACANCY_TITLE = "RAG Platform Engineer - Acme Robotics";
const CUSTOM_VACANCY_CONTENT =
  "Acme Robotics is hiring a RAG Platform Engineer for its knowledge team.\n\n" +
  "Requirements (required):\n" +
  "- Python: production experience building backend services.\n" +
  "- RAG: hands-on experience evaluating retrieval-augmented generation pipelines, including retrieval metrics and answer grounding.\n\n" +
  "Preferred:\n" +
  "- Experience with PostgreSQL.\n\n" +
  "Work mode: remote. Posted: 2026-11-20.";

const DELETE_VACANCY_TITLE = "Delete Me - Acme Robotics";
const DELETE_VACANCY_CONTENT =
  "Acme Robotics is hiring a temporary Test Engineer for a short project.\n\n" +
  "Requirements (required):\n" +
  "- Python scripting for test data preparation.\n\n" +
  "Work mode: onsite. Posted: 2026-11-21.";

function primaryNav(page: Page) {
  return page.locator('nav[aria-label="Primary navigation"]');
}

async function openImportDialog(page: Page) {
  await page.getByRole("button", { name: "Import source" }).click();
  const dialog = page.getByRole("dialog", { name: "Import source" });
  await expect(dialog).toBeVisible();
  return dialog;
}

async function fillPasteImport(page: Page, dialog: ReturnType<Page["getByRole"]>, title: string, content: string, uri?: string) {
  await dialog.locator("#import-kind").selectOption("vacancy");
  await dialog.locator("#import-title").fill(title);
  if (uri) await dialog.locator("#import-uri").fill(uri);
  await dialog.locator("#import-content").fill(content);
}

test("personal workspace: empty, starter sources, retry, versions, research citation, compare, runs", async ({
  page,
  request,
}) => {
  const consoleErrors = watchConsole(page);
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Personal spaces", exact: true })).toBeVisible();
  await expect(page.getByText("No personal spaces yet")).toBeVisible();
  await screenshot(page, "01-spaces-empty.png");

  await page.getByLabel("Workspace title").fill("S09 Personal Trial");
  await page.getByRole("form", { name: "Create a space" }).getByRole("button", { name: "Create a space" }).click();
  await page.waitForURL(/\/spaces\/[0-9a-f-]+\/materials$/);
  const match = page.url().match(/\/spaces\/([0-9a-f-]+)\/materials/);
  expect(match).not.toBeNull();
  workspaceId = match![1];
  await expect(page.getByRole("heading", { name: "Training sources" })).toBeVisible();
  await expect(page.locator(".starter-row")).toHaveCount(3);
  await expect(page.locator(".starter-row").filter({ hasText: "Resume" })).toHaveCount(1);
  await expect(page.locator(".starter-row").filter({ hasText: "RAG Engineer" })).toHaveCount(1);
  await expect(page.locator(".starter-row").filter({ hasText: "Project" })).toHaveCount(1);
  await screenshot(page, "02-materials-empty-starters.png");

  for (const [label, sourceText] of [
    ["Resume", "Synthetic Candidate"],
    ["RAG Engineer", "Vector Grove Labs"],
    ["Project", "TaskFlow Board"],
  ]) {
    const row = page.locator(".starter-row").filter({ hasText: label }).first();
    await row.getByRole("button", { name: "Add sample" }).click();
    await expect(page.locator(".source-row").filter({ hasText: sourceText }).first()).toBeVisible({ timeout: 45_000 });
  }
  await expect(page.locator(".starter-panel")).toHaveCount(0);
  await expect(page.locator(".source-row")).toHaveCount(3);
  await expect(page.getByText("3 items")).toBeVisible();

  let importAttempts = 0;
  await page.route("**/api/v1/spaces/*/sources", async (route) => {
    if (route.request().method() === "POST" && importAttempts === 0) {
      importAttempts += 1;
      await route.fulfill({
        status: 503,
        contentType: "application/json",
        body: JSON.stringify({
          code: "internal_error",
          message: "Temporary failure",
          retryable: true,
          request_id: "e2e-import-retry",
        }),
      });
      return;
    }
    if (route.request().method() === "POST") importAttempts += 1;
    await route.continue();
  });

  const dialog = await openImportDialog(page);
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  const retryDialog = await openImportDialog(page);
  await fillPasteImport(
    page,
    retryDialog,
    CUSTOM_VACANCY_TITLE,
    CUSTOM_VACANCY_CONTENT,
    "https://example.invalid/jobs/rag-platform",
  );
  await retryDialog.getByRole("button", { name: "Import source" }).click();
  await expect(retryDialog.getByRole("alert")).toContainText("Import could not be started");
  await expect(retryDialog.getByRole("alert")).toContainText("The server failed while processing this source");
  await expect(retryDialog.getByRole("button", { name: "Retry import" })).toBeVisible();
  await screenshot(page, "03-import-error-retry.png");
  await retryDialog.getByRole("button", { name: "Retry import" }).click();
  await expect(retryDialog).toBeHidden({ timeout: 45_000 });
  expect(importAttempts).toBe(2);
  await page.unroute("**/api/v1/spaces/*/sources");
  consoleErrors.length = 0;

  await expect(page.locator(".source-row")).toHaveCount(4);
  await expect(page.locator(".source-row").filter({ hasText: "RAG Platform Engineer" })).toHaveCount(1);
  await expect(page.locator(".detail-head h1")).toHaveText("RAG Platform Engineer");
  await expect(page.getByText("Version published and indexed")).toBeVisible();

  const projectRow = page.locator(".source-row").filter({ hasText: "TaskFlow Board" }).first();
  await projectRow.click();
  await expect(page.locator(".detail-head h1")).toHaveText("Project");
  await page.getByRole("button", { name: "Upload new version" }).click();
  const versionDialog = page.getByRole("dialog", { name: "Upload new version" });
  await expect(versionDialog).toBeVisible();
  await versionDialog.locator("#version-file").setInputFiles({
    name: "taskflow-v2.txt",
    mimeType: "text/plain",
    buffer: Buffer.from(
      "TaskFlow Board version two is a personal project written in TypeScript and React, with PostgreSQL storage and keyboard shortcuts.",
    ),
  });
  await versionDialog.getByRole("button", { name: "Upload version" }).click();
  await expect(versionDialog).toBeHidden({ timeout: 45_000 });
  await expect(page.locator(".version-row").filter({ hasText: "v2" }).first()).toBeVisible();
  await expect(page.locator(".version-row").filter({ hasText: "v2" }).first()).toContainText("Current");
  await expect(page.getByText("New version published")).toBeVisible();

  await page.getByRole("button", { name: "Exclude from search" }).click();
  await expect(page.getByRole("button", { name: "Include in search" })).toBeVisible();
  await expect(page.locator(".detail-head-badges")).toContainText("Excluded");
  await page.getByRole("button", { name: "Include in search" }).click();
  await expect(page.getByRole("button", { name: "Exclude from search" })).toBeVisible();

  await page.getByRole("button", { name: "Archive source" }).click();
  await expect(page.getByRole("button", { name: "Restore from archive" })).toBeVisible();
  await expect(page.locator(".detail-head-badges")).toContainText("Archived");
  const pinned = page.locator('nav[aria-label="Pinned views"]');
  await pinned.getByRole("link", { name: "Archived" }).click();
  await expect(page).toHaveURL(/view=archived/);
  await expect(page.locator(".source-row").filter({ hasText: "TaskFlow Board" }).first()).toBeVisible();
  await page.locator(".source-row").filter({ hasText: "TaskFlow Board" }).first().click();
  await page.getByRole("button", { name: "Restore from archive" }).click();
  await expect(page.getByRole("button", { name: "Archive source" })).toBeVisible();
  await pinned.getByRole("link", { name: "All sources" }).click();
  await expect(page).not.toHaveURL(/view=archived/);
  await expect(page.locator(".source-row")).toHaveCount(4);

  const deleteDialog = await openImportDialog(page);
  await fillPasteImport(page, deleteDialog, DELETE_VACANCY_TITLE, DELETE_VACANCY_CONTENT);
  await deleteDialog.getByRole("button", { name: "Import source" }).click();
  await expect(deleteDialog).toBeHidden({ timeout: 45_000 });
  await expect(page.locator(".detail-head h1")).toHaveText("Delete Me");
  await page.getByRole("button", { name: "Delete source" }).click();
  const confirmDialog = page.getByRole("dialog", { name: "Delete source" });
  await expect(confirmDialog).toBeVisible();
  await confirmDialog.locator("#delete-confirm").fill("DELETE");
  await confirmDialog.getByRole("button", { name: "Delete source" }).click();
  await expect(confirmDialog).toBeHidden();
  await expect(page.getByText("Source deleted at")).toBeVisible();
  await expect(page.locator(".detail-head h1")).toHaveText("Deleted source");
  await expect(page.getByText("Source deleted", { exact: true }).last()).toBeVisible();
  await expect(page.locator(".source-row").filter({ hasText: "Deleted source" })).toHaveCount(1);
  await expect(page.locator(".source-row")).toHaveCount(5);
  await screenshot(page, "04-materials-populated.png");

  await primaryNav(page).getByRole("link", { name: "Runs", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Runs and quality" })).toBeVisible();
  await expect(page.getByText("No question runs yet")).toBeVisible();
  await expect(page.getByRole("link", { name: "Go to Research" })).toBeVisible();

  await primaryNav(page).getByRole("link", { name: "Research", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Research", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Vacancy", exact: true }).click();
  await expect(page).toHaveURL(/kind=vacancy/);
  const question = "Where is RAG experience required and what in my work confirms it?";
  await page.getByRole("textbox", { name: "Question", exact: true }).fill(question);

  let unavailableInjected = false;
  await page.route("**/api/v1/spaces/*/questions", async (route) => {
    if (route.request().method() === "POST" && !unavailableInjected) {
      unavailableInjected = true;
      await route.fulfill({
        status: 503,
        contentType: "application/json",
        body: JSON.stringify({
          code: "model_unavailable",
          message: "The answer model is not available",
          retryable: true,
          request_id: "e2e-model",
        }),
      });
      return;
    }
    await route.continue();
  });
  await page.getByRole("button", { name: "Ask question" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "The answer model is not available" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Retrieved excerpts" })).toBeVisible();
  const excerptCount = await page.locator(".excerpt-item").count();
  expect(excerptCount).toBeGreaterThan(0);
  await expect(page.getByRole("button", { name: "Retry question" })).toBeVisible();
  await screenshot(page, "05-research-model-unavailable-excerpts.png");
  await page.getByRole("button", { name: "Retry question" }).click();
  await expect(page.getByRole("heading", { name: "Answered" })).toBeVisible({ timeout: 60_000 });
  await page.unroute("**/api/v1/spaces/*/questions");
  await expect(page.locator(".answer-panel")).toContainText("Simulated reference model");
  await expect(page.locator(".citation-chip").first()).toBeVisible();
  const runId = new URL(page.url()).searchParams.get("run");
  expect(runId).toBeTruthy();
  const runResponse = await request.get(`/api/v1/runs/${runId}`);
  expect(runResponse.status()).toBe(200);
  const run = await runResponse.json();
  const citation = run.citations[0];
  expect(citation).toBeTruthy();
  await page.locator(".citation-chip").first().click();
  const sourcePanel = page.getByRole("complementary", { name: "Exact source" }).or(
    page.locator('aside[aria-label="Exact source"]'),
  );
  await expect(sourcePanel).toBeVisible();
  const highlighted = sourcePanel.locator("mark.exact-highlight");
  await expect(highlighted).toBeVisible();
  expect(await highlighted.textContent()).toBe(citation.quote);
  await expect(sourcePanel).toContainText(`Version ${citation.revision}`);
  if (citation.page) await expect(sourcePanel).toContainText(`Page ${citation.page}`);
  await screenshot(page, "06-research-citation-panel.png");
  await page.keyboard.press("Escape");
  await expect(sourcePanel).toBeHidden();

  await page.getByRole("textbox", { name: "Question", exact: true }).fill("Which roles require PostgreSQL?");
  await page.getByRole("button", { name: "Ask question" }).click();
  await expect(page.locator(".answer-panel")).toContainText("Simulated reference model");
  await expect(page.locator(".citation-chip").first()).toBeVisible();
  await page.waitForFunction((previous) => {
    const current = new URLSearchParams(window.location.search).get("run");
    return Boolean(current) && current !== previous;
  }, runId!);
  const secondRunId = new URL(page.url()).searchParams.get("run");
  expect(secondRunId).toBeTruthy();
  await expect(page.locator(".answer-panel")).toContainText("Which roles require PostgreSQL?");
  await expect(page.locator(".answer-panel").getByText("Ready", { exact: true })).toBeVisible({
    timeout: 60_000,
  });

  await primaryNav(page).getByRole("link", { name: "Compare", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Compare requirements" })).toBeVisible();
  await expect(page.getByText("No saved reports yet")).toBeVisible();
  await page.getByLabel("Direction").fill("RAG");
  await page.getByRole("button", { name: "Create report" }).click();
  await expect(page).toHaveURL(/report=[0-9a-f-]+/);
  reportOneId = new URL(page.url()).searchParams.get("report")!;
  const reportView = page.locator(".report-view");
  await expect(reportView).toBeVisible();
  await expect(reportView).toContainText("Report");
  await expect(reportView).toContainText("Small sample: read absolute counts, not market shares");
  await expect(reportView.locator(".sample-grid")).toContainText("Matched sources");
  await screenshot(page, "07-compare-report.png");

  const matrixRows = page.locator(".matrix-table tbody tr.skill-row");
  await expect(matrixRows.first()).toBeVisible();
  const initialOrder = await page.locator(".matrix-table tbody tr.skill-row th button").allTextContents();
  await page.locator(".matrix-table th button", { hasText: "Preferred" }).click();
  await expect(page.locator(".matrix-table th").filter({ hasText: "Preferred" })).toHaveAttribute("aria-sort", "descending");
  await page.locator(".matrix-table th button", { hasText: "Skill" }).click();
  await expect(page.locator(".matrix-table th").filter({ hasText: "Skill" })).toHaveAttribute("aria-sort", "ascending");
  const sortedOrder = await page.locator(".matrix-table tbody tr.skill-row th button").allTextContents();
  expect(sortedOrder.length).toBe(initialOrder.length);

  await page.getByRole("button", { name: "Open RAG detail" }).click();
  const drawer = page.locator('aside[aria-label="Skill detail"]');
  await expect(drawer).toBeVisible();
  const firstCard = drawer.locator(".requirement-card").first();
  await expect(firstCard).toBeVisible();
  await firstCard.getByLabel("Manual priority").selectOption("preferred");
  await firstCard.getByRole("button", { name: "Save override" }).click();
  await expect(drawer.locator(".inline-alert-success")).toContainText("Saved preferred for RAG");
  await expect(drawer.locator(".inline-alert-success")).toBeVisible();

  const skillDetailResponse = await request.get(`/api/v1/reports/${reportOneId}/skills/rag`);
  expect(skillDetailResponse.status()).toBe(200);
  const skillDetail = await skillDetailResponse.json();
  const staleRequirement = skillDetail.vacancies[0];
  expect(staleRequirement.requirement_id).toBeTruthy();
  const externalPatch = await request.patch(`/api/v1/requirements/${staleRequirement.requirement_id}`, {
    data: {
      reviewer_value: "ambiguous",
      expected_version: staleRequirement.expected_version,
      expected_global_version: staleRequirement.latest_override_version ?? null,
    },
  });
  expect(externalPatch.status()).toBe(200);
  await firstCard.getByLabel("Manual priority").selectOption("required");
  await firstCard.getByRole("button", { name: "Save override" }).click();
  await expect(drawer.getByRole("alert")).toContainText("This requirement changed since you loaded it");
  await expect(drawer.locator(".inline-alert-success")).toHaveCount(0);
  await expect(drawer.locator(".requirement-card").first().locator(".requirement-badges")).toContainText("Ambiguous");
  const refreshedCard = drawer.locator(".requirement-card").first();
  await refreshedCard.getByLabel("Manual priority").selectOption("required");
  await refreshedCard.getByRole("button", { name: "Save override" }).click();
  await expect(drawer.locator(".inline-alert-success")).toContainText("Saved required for RAG");
  await screenshot(page, "08-compare-override-conflict-safe.png");
  await drawer.getByRole("button", { name: "Close skill detail" }).click();
  await expect(drawer).toBeHidden();

  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export Markdown" }).click();
  const download = await downloadPromise;
  const filename = download.suggestedFilename();
  expect(filename).toMatch(new RegExp(`^scout-report-${reportOneId}-\\d{4}-\\d{2}-\\d{2}\\.md$`));
  const stream = await download.createReadStream();
  const chunks: Buffer[] = [];
  for await (const chunk of stream) chunks.push(Buffer.from(chunk));
  const markdown = Buffer.concat(chunks).toString("utf8");
  expect(markdown).toContain("# Scout career report");
  expect(markdown).toContain(`- Report ID: \`${reportOneId}\``);
  expect(markdown).toContain("direction: RAG");
  expect(markdown).toContain("## Matrix");
  expect(markdown).toContain("| RAG |");

  const reportOneSample = await reportView.locator(".sample-grid").innerText();
  await page.getByLabel("Direction").fill("");
  await page.getByRole("button", { name: "Create report" }).click();
  await expect(page).toHaveURL(new RegExp(`report=(?!${reportOneId})[0-9a-f-]+`));
  reportTwoId = new URL(page.url()).searchParams.get("report")!;
  await expect(reportView).toContainText("No filters applied");
  await expect(page.locator(".report-history-item")).toHaveCount(2);
  await page.locator(".report-history-item").filter({ hasText: "Direction: RAG" }).click();
  await expect(page).toHaveURL(new RegExp(`report=${reportOneId}`));
  expect(await reportView.locator(".sample-grid").innerText()).toBe(reportOneSample);
  await expect(reportView).toContainText("Direction: RAG");
  await page.locator(".report-history-item").filter({ hasText: "No filters applied" }).click();
  await expect(page).toHaveURL(new RegExp(`report=${reportTwoId}`));

  await primaryNav(page).getByRole("link", { name: "Runs", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Runs and quality" })).toBeVisible();
  const runRows = page.locator(".run-row");
  await expect(runRows).toHaveCount(2);
  await expect(page.locator(".runs-list")).toContainText("1-2 of 2");
  await expect(page.getByRole("button", { name: "Next", exact: true }).last()).toBeDisabled();
  await expect(page.locator(".summary-strip")).toContainText("Runs on this page");
  await expect(page.locator(".summary-strip")).toContainText("$0.00");
  await expect(page.locator(".summary-strip")).toContainText("Simulated reference model");
  await runRows.filter({ hasText: "RAG experience" }).first().click();
  const runDetail = page.locator(".run-detail");
  await expect(runDetail).toBeVisible();
  await expect(runDetail).toContainText("RAG experience");
  await expect(runDetail).toContainText("Simulated reference model");
  await expect(runDetail).toContainText("Claims and citations");
  await expect(runDetail).toContainText("Calls");
  await expect(runDetail).toContainText("Citations");
  await expect(runDetail).toContainText("$0.00");
  await expect(runDetail).toContainText("not evaluated");
  await screenshot(page, "09-runs-history-detail.png");

  const unexpectedConsoleErrors = consoleErrors.filter(
    (entry) =>
      !/status of (503 \(Service Unavailable\)|409 \(Conflict\))/.test(entry),
  );
  expect(unexpectedConsoleErrors, unexpectedConsoleErrors.join("\n")).toEqual([]);
});

test("manual ten-vacancy fixture matches independently tallied matrix and export", async ({ page, request }) => {
  const errors = watchConsole(page);
  const seeded = await seedManualFixture(request);
  manualSpaceId = seeded.spaceId;
  manualReportId = seeded.reportId;
  const expected = loadExpectations();
  expect(loadFixture().documents).toHaveLength(13);

  await page.goto(`/spaces/${manualSpaceId}/compare?report=${manualReportId}`);
  const reportView = page.locator(".report-view");
  await expect(reportView).toBeVisible();
  await expect(reportView).not.toContainText("Small sample: read absolute counts, not market shares");
  await expect(reportView.locator(".sample-grid")).toBeVisible();
  const sampleCells = await reportView.locator(".sample-cell").evaluateAll((cells) =>
    cells.map((cell) => ({
      label: cell.querySelector(".label")?.textContent?.trim() ?? "",
      value: cell.querySelector(".sample-value")?.textContent?.trim() ?? "",
    })),
  );
  const sampleByLabel = new Map(sampleCells.map((cell) => [cell.label, cell.value]));
  expect(sampleByLabel.get("Matched sources")).toBe("10");
  expect(sampleByLabel.get("Unique documents")).toBe("10");
  expect(sampleByLabel.get("Duplicates removed")).toBe("0 duplicates");
  expect(sampleByLabel.get("Live N")).toBe("10");
  expect(sampleByLabel.get("Unrecognized")).toBe("0 documents");
  expect(sampleByLabel.get("Lost")).toBe("0 vacancies");

  const matrix = await page.locator(".matrix-table tbody tr.skill-row").evaluateAll((rows) =>
    rows.map((row) => {
      const cells = Array.from(row.querySelectorAll("td")).map((cell) => cell.textContent?.trim() ?? "");
      const name = row.querySelector("th button")?.textContent?.trim() ?? "";
      return { name, cells };
    }),
  );
  expect(matrix).toHaveLength(expected.skills.length);
  for (const skill of expected.skills) {
    const row = matrix.find((item) => item.name.replace(/\s+/g, " ").trim() === skill.skill_label);
    expect(row, `missing matrix row for ${skill.skill_label}`).toBeTruthy();
    expect(row!.cells[0]).toBe(`${skill.required_count} · ${expectedShare(skill.required_share)}`);
    expect(row!.cells[1]).toBe(`${skill.preferred_count} · ${expectedShare(skill.preferred_share)}`);
    expect(row!.cells[2]).toBe(`${skill.ambiguous_count} · ${expectedShare(skill.ambiguous_share)}`);
    expect(row!.cells[3]).toBe(String(skill.conflict_count));
    expect(row!.cells[4]).toBe(String(skill.review_required_mentions));
    const profileText =
      profileStatusLabel(skill.profile_status) +
      (skill.learning_only_count > 0 ? ` · ${skill.learning_only_count} course only` : "");
    expect(row!.cells[5]).toBe(profileText);
  }

  const pythonRow = matrix.find((item) => item.name.replace(/\s+/g, " ").trim() === "Python");
  expect(pythonRow?.cells[0]).toBe("8 · 80%");
  expect(pythonRow?.cells[1]).toBe("0 · 0%");
  expect(pythonRow?.cells[3]).toBe("1");
  expect(pythonRow?.cells[5]).toBe("Confirmed");
  const javaRow = matrix.find((item) => item.name.replace(/\s+/g, " ").trim() === "Java");
  expect(javaRow?.cells[0]).toBe("0 · 0%");
  expect(javaRow?.cells[1]).toBe("1 · 10%");
  expect(javaRow?.cells[3]).toBe("0");
  const kotlinRow = matrix.find((item) => item.name.replace(/\s+/g, " ").trim() === "Kotlin");
  expect(kotlinRow?.cells[0]).toBe("0 · 0%");
  expect(kotlinRow?.cells[5]).toBe("Not confirmed");
  const ragRow = matrix.find((item) => item.name.replace(/\s+/g, " ").trim() === "RAG");
  expect(ragRow?.cells[5]).toBe("Not confirmed · 2 course only");

  await page.locator(".collapsible-head").filter({ hasText: "Alternative groups" }).click();
  const alternativePanel = page.locator("#acc-alternative-groups");
  await expect(alternativePanel).toBeVisible();
  await expect(alternativePanel).toContainText("Required · version 1 · Java / Kotlin");
  await expect(alternativePanel).toContainText("Java or Kotlin for backend services.");
  await page.locator(".collapsible-head").filter({ hasText: "Conflicts" }).click();
  const conflictPanel = page.locator("#acc-conflicts");
  await expect(conflictPanel).toContainText("Python");
  await expect(conflictPanel).toContainText("Required / Preferred");

  await page.getByRole("button", { name: "Open RAG detail" }).click();
  const drawer = page.locator('aside[aria-label="Skill detail"]');
  await expect(drawer).toBeVisible();
  await expect(drawer.locator(".profile-evidence-list")).toContainText("Course only");
  await expect(drawer.locator(".profile-evidence-list")).toContainText("Not claimed");
  const ragCard = drawer.locator(".requirement-card").filter({ hasText: "Vector Grove Labs" }).first();
  await expect(ragCard).toContainText("RAG: hands-on experience evaluating retrieval-augmented generation pipelines");
  await screenshot(page, "10-manual-matrix-detail.png");
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();

  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export Markdown" }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(
    new RegExp(`^scout-report-${manualReportId}-\\d{4}-\\d{2}-\\d{2}\\.md$`),
  );
  const stream = await download.createReadStream();
  const chunks: Buffer[] = [];
  for await (const chunk of stream) chunks.push(Buffer.from(chunk));
  const markdown = Buffer.concat(chunks).toString("utf8");
  for (const line of [
    "| Python | 8 | 0 | 0 | 0 | 0 | 1 | 80.0% | 0.0% | 0.0% | confirmed |",
    "| SQL | 2 | 3 | 0 | 0 | 0 | 0 | 20.0% | 30.0% | 0.0% | confirmed |",
    "| Docker | 2 | 1 | 0 | 0 | 0 | 0 | 20.0% | 10.0% | 0.0% | not_confirmed |",
    "| RAG | 1 | 2 | 0 | 0 | 0 | 0 | 10.0% | 20.0% | 0.0% | not_confirmed |",
    "| PostgreSQL | 1 | 1 | 0 | 0 | 0 | 0 | 10.0% | 10.0% | 0.0% | not_confirmed |",
    "| React | 1 | 1 | 0 | 0 | 0 | 0 | 10.0% | 10.0% | 0.0% | confirmed |",
    "| TypeScript | 1 | 0 | 0 | 0 | 0 | 0 | 10.0% | 0.0% | 0.0% | not_confirmed |",
    "| Java | 0 | 1 | 0 | 0 | 0 | 0 | 0.0% | 10.0% | 0.0% | not_confirmed |",
    "| Kotlin | 0 | 0 | 0 | 1 | 0 | 0 | 0.0% | 0.0% | 0.0% | not_confirmed |",
  ]) {
    expect(markdown).toContain(line);
  }
  expect(markdown).toContain("- RAG: required 1/10, preferred 2, ambiguous 0, profile not_confirmed, learning-only 2, conflicts 0");
  expect(markdown).toContain("priorities required, preferred");
  expect(markdown).toContain("Java, Kotlin");

  await page.goto(`/spaces/${manualSpaceId}/materials?kind=vacancy`);
  await page.locator(".source-row").filter({ hasText: "Vector Grove" }).first().click();
  await page.getByRole("tab", { name: "Evidence" }).click();
  const rag = page.locator(".req-accordion").filter({ hasText: "Course only" }).first();
  await expect(rag.locator(".req-row")).toHaveAttribute("aria-expanded", "true");
  await expect(rag.locator(".profile-hit-block:visible")).toHaveCount(1);
  await rag.locator("summary").click();
  await expect(rag.locator(".profile-hit-block:visible")).toHaveCount(2);
  await rag.locator(".req-row").click();
  await expect(rag.locator(".req-panel")).toHaveAttribute("inert", "");

  await page.route("**/api/v1/spaces/*/sources?*", async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    data.items = data.items.filter((item: { kind: string }) => item.kind === "vacancy");
    await route.fulfill({ response, json: data });
  });
  await page.route("**/api/v1/reports/*", async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    const skill = data.skills.find((item: { skill_id: string }) => item.skill_id === "rag");
    const first = skill.profile_evidence.find((item: { classification: string }) => item.classification === "learning_only");
    first.evidence_lost = true;
    first.quote = null;
    await route.fulfill({ response, json: data });
  });
  await page.reload();
  await expect(rag.locator("a.profile-source-link")).toHaveCount(1);
  await expect(rag.locator("summary")).toHaveCount(0);
  await expect(rag).toContainText("1 excerpt deleted");
  await page.locator(".sort-toggle").click();
  await page.getByRole("button", { name: "Filter sources" }).click();
  await page.locator("#source-filter-panel input[type=checkbox]").last().uncheck();
  await expect(page).toHaveURL(/excluded=hide/);
  await page.reload();
  await expect(page.locator(".sort-toggle")).toHaveAttribute("aria-label", "Sort by updated ascending");
  await page.getByRole("button", { name: "Filter sources" }).click();
  await expect(page.locator("#source-filter-panel input[type=checkbox]").last()).not.toBeChecked();

  expect(errors, errors.join("\n")).toEqual([]);
});

test("responsive layouts, burger, reduced motion, console and demo isolation", async ({ page, browser, request }) => {
  const errors = watchConsole(page);
  const routes = [
    { name: "materials", path: `/spaces/${workspaceId}/materials?kind=vacancy` },
    { name: "research", path: `/spaces/${workspaceId}/research` },
    { name: "compare", path: `/spaces/${manualSpaceId}/compare?report=${manualReportId}` },
    { name: "runs", path: `/spaces/${workspaceId}/runs` },
    { name: "demo", path: "/demo" },
  ];

  for (const width of [320, 375, 1440]) {
    await page.setViewportSize({ width, height: width === 1440 ? 900 : 812 });
    for (const route of routes) {
      await page.goto(route.path);
      await page.waitForLoadState("networkidle");
      await expectNoHorizontalOverflow(page);
    }
  }

  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto(`/spaces/${workspaceId}/materials?kind=vacancy`);
  await page.waitForLoadState("networkidle");
  const burger = page.getByRole("button", { name: "Open navigation" });
  await expect(burger).toBeVisible();
  await expect(burger).toHaveAttribute("aria-expanded", "false");
  await burger.click();
  await expect(burger).toHaveAttribute("aria-expanded", "true");
  await expect(page.locator("#app-sidebar")).toHaveClass(/sidebar-open/);
  await page.keyboard.press("Escape");
  await expect(burger).toHaveAttribute("aria-expanded", "false");
  await expect(page.locator("#app-sidebar")).not.toHaveClass(/sidebar-open/);
  const dialog = await openImportDialog(page);
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();

  const reducedContext = await browser.newContext({
    baseURL: test.info().project.use.baseURL,
    reducedMotion: "reduce",
    viewport: { width: 375, height: 812 },
  });
  const reducedPage = await reducedContext.newPage();
  const reducedErrors = watchConsole(reducedPage);
  await reducedPage.goto(`/spaces/${workspaceId}/materials`);
  await reducedPage.waitForLoadState("networkidle");
  await expectNoHorizontalOverflow(reducedPage);
  const duration = await reducedPage.locator(".btn").first().evaluate((element) => getComputedStyle(element).transitionDuration);
  expect(parseFloat(duration)).toBeLessThan(0.01);
  expect(reducedErrors).toEqual([]);
  await reducedContext.close();

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/demo");
  await expect(page.getByRole("heading", { name: "Demo corpus", exact: true })).toBeVisible();
  await expect(page.getByText("Read-only demo corpus")).toBeVisible();
  await expect(page.getByText("Simulated data").first()).toBeVisible();
  await expect(page.locator(".demo-meta-strip")).toContainText("45");
  await expect(page.locator(".demo-meta-strip")).toContainText("40");
  const askResponse = await request.post("/api/v1/ask", {
    data: { question: "Where do they require experience evaluating RAG and what in my work confirms it?" },
  });
  expect(askResponse.status()).toBe(200);
  const ask = await askResponse.json();
  await page.getByRole("button", { name: /Recorded question/ }).click();
  const demoAnswer = page.locator(".demo-answer");
  await expect(demoAnswer).toBeVisible();
  await expect(demoAnswer).toContainText("Pre-recorded");
  await expect(demoAnswer).toContainText("Insufficient evidence");
  await expect(demoAnswer).toContainText("Simulated reference model");
  expect((await demoAnswer.locator(".citation-row-link").count())).toBe(ask.citations.length);
  await demoAnswer.locator(".citation-row-link").first().click();
  const highlight = page.locator(".demo-document mark.exact-highlight");
  await expect(highlight).toBeVisible();
  expect(await highlight.textContent()).toBe(ask.citations[0].quote);
  await expect(page.locator(".page-shell")).not.toContainText("S09 Personal Trial");
  await expect(page.locator(".page-shell")).not.toContainText("RAG Platform Engineer");
  await screenshot(page, "11-demo-citation-highlight.png");
  expect(errors, errors.join("\n")).toEqual([]);
});

test("state captures: open mobile menu and loading skeleton", async ({ page }) => {
  let injectedUrl: string | undefined;
  const errors = watchConsole(page, (url, text) => {
    if (url !== injectedUrl || !text.startsWith("Failed to load resource: the server responded with a status of 500")) return false;
    injectedUrl = undefined;
    return true;
  });
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto(`/spaces/${workspaceId}/materials?kind=vacancy`);
  await page.waitForLoadState("networkidle");
  const burger = page.getByRole("button", { name: "Open navigation" });
  await burger.click();
  await expect(page.locator("#app-sidebar")).toHaveClass(/sidebar-open/);
  await screenshot(page, "12-mobile-menu-open-375.png");
  await page.keyboard.press("Escape");
  await expect(page.locator("#app-sidebar")).not.toHaveClass(/sidebar-open/);

  let release: (() => void) | null = null;
  let intercepted = false;
  await page.route("**/api/v1/spaces/*/sources*", async (route) => {
    if (!intercepted && route.request().method() === "GET") {
      intercepted = true;
      await new Promise<void>((resolve) => {
        release = resolve;
      });
      await route.continue();
      return;
    }
    await route.continue();
  });
  const navigation = page.goto(`/spaces/${workspaceId}/materials?kind=vacancy`, { waitUntil: "commit" });
  await expect(page.locator(".skeleton-list").first()).toBeVisible();
  await expect.poll(() => Boolean(release)).toBe(true);
  await screenshot(page, "13-materials-loading-skeleton.png");
  release!();
  await navigation;
  await expect(page.locator(".skeleton-list")).toHaveCount(0);
  const firstSource = page.locator(".source-row").filter({ hasText: "Vector Grove Labs" }).first();
  await expect(firstSource).toBeVisible();
  await firstSource.click();
  await expect(page.locator(".detail-head h1")).toBeVisible();
  await page.getByRole("button", { name: "Back to list" }).click();
  await expect(firstSource).toBeVisible();
  await expect(page).not.toHaveURL(/source=/);
  await page.reload();
  await expect(firstSource).toBeVisible();
  await page.unroute("**/api/v1/spaces/*/sources*");
  const loaded = page.waitForResponse((response) =>
    response.ok() && new URL(response.url()).pathname.startsWith(`/api/v1/spaces/${workspaceId}/sources/`),
  );
  await firstSource.click();
  const detailUrl = (await loaded).url();
  await page.getByRole("button", { name: "Filter sources" }).click();
  await expect(page.locator("#source-filter-panel")).toBeVisible();
  await page.route((url) => url.href === detailUrl, async (route) => {
    injectedUrl = route.request().url();
    await route.fulfill({ status: 500, json: { code: "internal_error", message: "Failed", retryable: true } });
  }, { times: 1 });
  await firstSource.click();
  await expect(page.getByText("Source could not be loaded")).toBeVisible();
  await page.getByRole("button", { name: "Back to list" }).click();
  await expect(firstSource).toBeVisible();
  expect(errors, errors.join("\n")).toEqual([]);
});

