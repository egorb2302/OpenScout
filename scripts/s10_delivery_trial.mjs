import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { chromium } from "../web/node_modules/playwright/index.mjs";

function parseArgs(argv) {
  const args = {};
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i].startsWith("--")) {
      args[argv[i].slice(2)] = argv[i + 1];
      i += 1;
    }
  }
  return args;
}

const args = parseArgs(process.argv.slice(2));
const phase = args.phase ?? "first";
const baseUrl = (args["base-url"] ?? "http://127.0.0.1:3712").replace(/\/+$/, "");
const evidenceDir = path.resolve(args["evidence-dir"] ?? "reviews/S10/evidence");
const shotDir = path.join(evidenceDir, "delivery-ui");
mkdirSync(shotDir, { recursive: true });

const checks = {};
const consoleErrors = [];
const screenshots = [];
const browser = await chromium.launch({ channel: "msedge" }).catch(() => chromium.launch());
const context = await browser.newContext({ baseURL: baseUrl, viewport: { width: 1440, height: 900 } });
const page = await context.newPage();
page.on("console", (message) => {
  if (message.type() === "error") consoleErrors.push(message.text());
});
page.on("pageerror", (error) => consoleErrors.push(String(error)));

async function shot(name) {
  const target = path.join(shotDir, name);
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: target, fullPage: false });
  screenshots.push(`delivery-ui/${name}`);
}

async function waitJob(jobId) {
  const deadline = Date.now() + 45000;
  let last = null;
  while (Date.now() < deadline) {
    const response = await fetch(`${baseUrl}/api/v1/jobs/${jobId}`);
    if (response.ok) {
      last = await response.json();
      if (last.stage === "ready") return last;
      if (["failed", "cancelled"].includes(last.stage)) {
        throw new Error(`Upload job ended ${last.stage}: ${last.error_code ?? ""}`);
      }
    }
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  throw new Error(`Upload job did not finish: ${JSON.stringify(last)}`);
}

let payload = {};
try {
  if (phase === "first") {
    const title = `S10 delivery ${Date.now()}`;
    await page.goto("/", { waitUntil: "networkidle" });
    await page.waitForSelector("html.is-ready");
    checks.empty_root_ready = await page
      .getByRole("heading", { name: "Personal spaces", exact: true })
      .isVisible();
    await page.getByLabel("Workspace title").fill(title);
    await page.getByRole("form", { name: "Create a space" }).getByRole("button", { name: "Create a space" }).click();
    await page.waitForURL(/\/spaces\/[0-9a-f-]+\/materials$/);
    const workspaceId = page.url().match(/\/spaces\/([0-9a-f-]+)\/materials/)?.[1] ?? "";
    checks.created_workspace = Boolean(workspaceId);
    await page.waitForSelector("html.is-ready");
    await page.locator(".starter-row").first().waitFor({ state: "visible", timeout: 15000 });
    checks.three_starters = (await page.locator(".starter-row").count()) === 3;
    for (const [label, sourceText] of [
      ["Resume", "Synthetic Candidate"],
      ["RAG Engineer", "Vector Grove Labs"],
      ["Project", "TaskFlow Board"],
    ]) {
      const row = page.locator(".starter-row").filter({ hasText: label }).first();
      await row.getByRole("button", { name: "Add sample" }).click();
      await page.locator(".source-row").filter({ hasText: sourceText }).first().waitFor({ state: "visible", timeout: 45000 });
    }
    await page.waitForFunction(
      () => {
        const rows = [...document.querySelectorAll(".source-row")];
        return (
          rows.length === 3 &&
          rows.every((row) => !/Queued|Parsing|Chunking|Embedding/.test(row.textContent ?? ""))
        );
      },
      null,
      { timeout: 45000 },
    );
    checks.three_starters_ready = (await page.locator(".source-row").count()) === 3;

    const uploadResult = await page.evaluate(async (spaceId) => {
      const form = new FormData();
      form.append("kind", "note");
      form.append("title", "Delivery note");
      form.append("file", new File(["Uploaded delivery note with RAG context."], "delivery-note.txt", { type: "text/plain" }));
      const response = await fetch(`/api/v1/spaces/${spaceId}/sources`, {
        method: "POST",
        headers: { "Idempotency-Key": `s10-delivery-upload-${Date.now()}` },
        body: form,
      });
      return { status: response.status, body: await response.json() };
    }, workspaceId);
    checks.upload_accepted = uploadResult.status === 202;
    const uploadedJob = await waitJob(uploadResult.body.job_id);
    checks.uploaded_source_ready = uploadedJob.stage === "ready";
    await page.reload({ waitUntil: "networkidle" });
    await page.waitForSelector("html.is-ready");
    await page.locator(".source-row").filter({ hasText: "Delivery note" }).first().waitFor({ state: "visible", timeout: 30000 });
    checks.uploaded_source_in_list = (await page.locator(".source-row").count()) === 4;

    await page.locator('nav[aria-label="Primary navigation"]').getByRole("link", { name: "Research", exact: true }).click();
    await page.getByRole("button", { name: "Vacancy", exact: true }).click();
    await page.locator("#research-question").fill("Where is RAG experience required and what in my work confirms it?");
    await page.getByRole("button", { name: "Ask question" }).click();
    await page.locator(".answer-panel .badge", { hasText: "Ready" }).waitFor({ state: "visible", timeout: 60000 });
    checks.research_ready = (await page.locator(".answer-panel").innerText()).includes("Simulated reference model");
    await page.locator(".citation-chip").first().click();
    await page.locator(".source-panel mark.exact-highlight").waitFor({ state: "visible", timeout: 30000 });
    checks.exact_citation_highlight = ((await page.locator(".source-panel mark.exact-highlight").textContent()) ?? "").length > 0;
    const runId = new URL(page.url()).searchParams.get("run") ?? "";
    checks.run_id = Boolean(runId);
    await shot("01-research-first-report.png");

    await page.locator('nav[aria-label="Primary navigation"]').getByRole("link", { name: "Compare", exact: true }).click();
    await page.locator("#report-direction").fill("RAG");
    await page.getByRole("button", { name: "Create report" }).click();
    await page.locator(".report-view").waitFor({ state: "visible", timeout: 60000 });
    const reportId = new URL(page.url()).searchParams.get("report") ?? "";
    checks.report_created = Boolean(reportId);
    checks.small_sample_warning = (await page.locator(".report-view").innerText()).includes(
      "Small sample: read absolute counts, not market shares",
    );
    await shot("02-compare-first-report.png");
    const downloadPromise = page.waitForEvent("download");
    await page.getByRole("button", { name: "Export Markdown" }).click();
    const download = await downloadPromise;
    const exportText = readFileSync((await download.path()) ?? "", "utf8");
    checks.export_filename = new RegExp(`^scout-report-${reportId}-\\d{4}-\\d{2}-\\d{2}\\.md$`).test(download.suggestedFilename());
    checks.export_content = exportText.includes("# Scout career report") && exportText.includes(reportId) && exportText.includes("RAG");

    const runsResponse = await fetch(`${baseUrl}/api/v1/spaces/${workspaceId}/runs?limit=100`);
    const runsBody = await runsResponse.json();
    const listedRun = (runsBody.items ?? []).find((item) => item.run_id === runId);
    checks.run_in_history = Boolean(listedRun) && listedRun.status === "ready";
    const reportResponse = await fetch(`${baseUrl}/api/v1/reports/${reportId}`);
    const reportBody = await reportResponse.json();
    checks.report_history_consistent =
      listedRun?.question === "Where is RAG experience required and what in my work confirms it?" &&
      reportBody.report_id === reportId &&
      exportText.includes(reportId) &&
      reportBody.sample?.valid_unique_vacancies >= 1;

    await page.locator('nav[aria-label="Primary navigation"]').getByRole("link", { name: "Runs", exact: true }).click();
    await page.getByRole("heading", { name: "Runs and quality" }).waitFor({ state: "visible", timeout: 30000 });
    await page.locator(".run-row").first().waitFor({ state: "visible", timeout: 30000 });
    checks.runs_history = (await page.locator(".run-row").count()) >= 1;
    await page.locator(".run-row").first().click();
    await page.locator(".run-detail").waitFor({ state: "visible", timeout: 30000 });
    const detailText = await page.locator(".run-detail").innerText();
    checks.run_detail_consistent = detailText.includes("Simulated reference model") && detailText.includes("$0.00");
    await shot("03-runs-detail.png");

    const storage = await page.evaluate(() => ({
      local: window.localStorage.length,
      session: window.sessionStorage.length,
    }));
    checks.empty_browser_storage = storage.local === 0 && storage.session === 0;
    checks.no_console_errors = consoleErrors.length === 0;

    payload = {
      phase,
      base_url: baseUrl,
      workspace_id: workspaceId,
      workspace_title: title,
      report_id: reportId,
      run_id: runId,
      uploaded_source_id: uploadResult.body.source_id,
      uploaded_job_id: uploadResult.body.job_id,
      report_sample: reportBody.sample,
      export_filename: download.suggestedFilename(),
      checks,
      console_errors: consoleErrors,
      screenshots,
    };
    checks.passed = Object.values(checks).every(Boolean);
    payload.checks = checks;
    writeFileSync(path.join(evidenceDir, "s10-delivery-first.json"), `${JSON.stringify(payload, null, 2)}\n`, "utf8");
    console.log(JSON.stringify({ passed: payload.checks.passed, report: path.join(evidenceDir, "s10-delivery-first.json"), checks }));
  } else if (phase === "delete") {
    const workspaceId = args["workspace-id"] ?? "";
    const title = args["workspace-title"] ?? "";
    if (!workspaceId || !title) throw new Error("delete phase requires --workspace-id and --workspace-title");
    await page.goto("/", { waitUntil: "networkidle" });
    await page.waitForSelector("html.is-ready");
    const row = page.locator(".space-row").filter({ hasText: title });
    await row.waitFor({ state: "visible", timeout: 15000 });
    checks.workspace_row_visible = (await row.count()) === 1;
    await row.getByRole("button", { name: `Delete ${title}` }).click();
    const dialog = page.getByRole("dialog", { name: "Delete workspace" });
    await dialog.waitFor({ state: "visible", timeout: 10000 });
    const confirm = dialog.getByRole("button", { name: "Delete workspace" });
    checks.confirm_disabled_initially = await confirm.isDisabled();
    await dialog.getByLabel("Type the workspace title to confirm").fill("wrong title");
    checks.confirm_disabled_on_wrong_title = await confirm.isDisabled();
    await shot("04-delete-workspace-dialog.png");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await page.waitForTimeout(150);
    checks.cancel_keeps_workspace = !(await dialog.isVisible()) && (await row.count()) === 1;

    await row.getByRole("button", { name: `Delete ${title}` }).click();
    await dialog.getByLabel("Type the workspace title to confirm").fill(title);
    checks.confirm_enabled_on_exact_title = await confirm.isEnabled();
    await confirm.click();
    await dialog.waitFor({ state: "hidden", timeout: 30000 });
    await page.locator(".space-row").filter({ hasText: title }).waitFor({ state: "detached", timeout: 15000 });
    checks.workspace_removed_from_list = (await page.locator(".space-row").filter({ hasText: title }).count()) === 0;
    const missing = await fetch(`${baseUrl}/api/v1/spaces/${workspaceId}`);
    const missingBody = await missing.json();
    checks.api_404_after_delete = missing.status === 404 && missingBody.code === "workspace_not_found";
    await page.setViewportSize({ width: 375, height: 800 });
    await page.goto("/", { waitUntil: "networkidle" });
    await page.waitForSelector("html.is-ready");
    const overflow = await page.evaluate(() => ({
      doc: document.documentElement.scrollWidth - window.innerWidth,
      body: document.body.scrollWidth - window.innerWidth,
    }));
    checks.no_horizontal_overflow_375 = overflow.doc <= 1 && overflow.body <= 1;
    await shot("05-spaces-after-delete-mobile.png");
    checks.empty_browser_storage = await page.evaluate(
      () => window.localStorage.length === 0 && window.sessionStorage.length === 0,
    );
    checks.no_console_errors = consoleErrors.length === 0;
    checks.passed = Object.values(checks).every(Boolean);
    payload = {
      phase,
      base_url: baseUrl,
      workspace_id: workspaceId,
      workspace_title: title,
      checks,
      console_errors: consoleErrors,
      screenshots,
    };
    writeFileSync(path.join(evidenceDir, "s10-delivery-delete.json"), `${JSON.stringify(payload, null, 2)}\n`, "utf8");
    console.log(JSON.stringify({ passed: payload.checks.passed, report: path.join(evidenceDir, "s10-delivery-delete.json"), checks }));
  } else {
    throw new Error(`Unknown phase: ${phase}`);
  }
} catch (error) {
  consoleErrors.push(`script_error: ${String(error?.message ?? error)}`);
  checks.script_error = false;
  checks.passed = false;
  payload = { phase, base_url: baseUrl, checks, console_errors: consoleErrors, screenshots };
  writeFileSync(path.join(evidenceDir, `s10-delivery-${phase}.json`), `${JSON.stringify(payload, null, 2)}\n`, "utf8");
  console.log(JSON.stringify({ passed: false, error: String(error?.message ?? error), checks }));
  process.exitCode = 1;
} finally {
  await context.close();
  await browser.close();
}
if (!payload.checks?.passed) process.exitCode = 1;
