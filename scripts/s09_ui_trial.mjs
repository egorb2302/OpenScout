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
const baseUrl = (args["base-url"] ?? "http://127.0.0.1:3712").replace(/\/+$/, "");
const evidenceDir = path.resolve(args["evidence-dir"] ?? "reviews/S09/evidence");
const shotDir = path.join(evidenceDir, "ui-trial");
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
  screenshots.push(`ui-trial/${name}`);
}

let workspaceId = "";
let reportId = "";
let runId = "";
let exportName = "";
let exportText = "";
let highlighted = "";
let overflow = [];

try {
  await page.goto("/", { waitUntil: "networkidle" });
  await page.waitForSelector("html.is-ready");
  checks.empty_root_ready = await page.getByRole("heading", { name: "Personal spaces" }).isVisible();
  await page.getByLabel("Workspace title").fill(`S09 UI trial ${Date.now()}`);
  await page.getByRole("form", { name: "Create a space" }).getByRole("button", { name: "Create a space" }).click();
  await page.waitForURL(/\/spaces\/[0-9a-f-]+\/materials$/);
  workspaceId = page.url().match(/\/spaces\/([0-9a-f-]+)\/materials/)?.[1] ?? "";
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

  await page.locator('nav[aria-label="Primary navigation"]').getByRole("link", { name: "Research", exact: true }).click();
  await page.getByRole("button", { name: "Vacancy", exact: true }).click();
  await page.locator("#research-question").fill("Where is RAG experience required and what in my work confirms it?");
  await page.getByRole("button", { name: "Ask question" }).click();
  await page.locator(".answer-panel .badge", { hasText: "Ready" }).waitFor({ state: "visible", timeout: 60000 });
  checks.research_ready = (await page.locator(".answer-panel").innerText()).includes("Simulated reference model");
  await page.locator(".citation-chip").first().click();
  await page.locator(".source-panel mark.exact-highlight").waitFor({ state: "visible", timeout: 30000 });
  highlighted = (await page.locator(".source-panel mark.exact-highlight").textContent()) ?? "";
  checks.exact_citation_highlight = highlighted.length > 0;
  runId = new URL(page.url()).searchParams.get("run") ?? "";
  checks.run_id = Boolean(runId);
  await shot("01-research-citation.png");

  await page.locator('nav[aria-label="Primary navigation"]').getByRole("link", { name: "Compare", exact: true }).click();
  await page.locator("#report-direction").fill("RAG");
  await page.getByRole("button", { name: "Create report" }).click();
  await page.locator(".report-view").waitFor({ state: "visible", timeout: 60000 });
  reportId = new URL(page.url()).searchParams.get("report") ?? "";
  checks.report_created = Boolean(reportId);
  checks.small_sample_warning = (await page.locator(".report-view").innerText()).includes(
    "Small sample: read absolute counts, not market shares",
  );
  await page.getByRole("button", { name: "Open RAG detail" }).click();
  await page.locator('aside[aria-label="Skill detail"]').waitFor({ state: "visible", timeout: 30000 });
  const firstCard = page.locator('aside[aria-label="Skill detail"] .requirement-card').first();
  await firstCard.getByLabel("Manual priority").selectOption("preferred");
  await firstCard.getByRole("button", { name: "Save override" }).click();
  await page.locator('aside[aria-label="Skill detail"] .inline-alert-success').waitFor({ state: "visible", timeout: 30000 });
  checks.override_saved = true;
  await shot("02-compare-override.png");
  await page.getByRole("button", { name: "Close skill detail" }).click();

  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export Markdown" }).click();
  const download = await downloadPromise;
  exportName = download.suggestedFilename();
  exportText = readFileSync((await download.path()) ?? "", "utf8");
  checks.export_filename = new RegExp(`^scout-report-${reportId}-\\d{4}-\\d{2}-\\d{2}\\.md$`).test(exportName);
  checks.export_content = exportText.includes("# Scout career report") && exportText.includes(reportId);

  await page.locator('nav[aria-label="Primary navigation"]').getByRole("link", { name: "Runs", exact: true }).click();
  await page.getByRole("heading", { name: "Runs and quality" }).waitFor({ state: "visible", timeout: 30000 });
  await page.locator(".run-row").first().waitFor({ state: "visible", timeout: 30000 });
  checks.runs_history = (await page.locator(".run-row").count()) >= 1;
  await page.locator(".run-row").first().click();
  const runDetail = page.locator(".run-detail");
  await runDetail.waitFor({ state: "visible", timeout: 30000 });
  const detailText = await runDetail.innerText();
  checks.run_detail = detailText.includes("Simulated reference model") && detailText.includes("$0.00");
  await shot("03-runs-detail.png");

  await page.goto("/demo", { waitUntil: "networkidle" });
  await page.waitForSelector("html.is-ready");
  checks.demo_labelled = (await page.locator(".page-shell").innerText()).includes("Read-only demo corpus");
  await page.getByRole("button", { name: /Recorded question/ }).click();
  await page.locator(".demo-answer").waitFor({ state: "visible", timeout: 30000 });
  checks.demo_answer = (await page.locator(".demo-answer").innerText()).includes("Simulated reference model");
  const ask = await page.evaluate(async () => {
    const response = await fetch("/api/v1/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question: "Where do they require experience evaluating RAG and what in my work confirms it?",
      }),
    });
    return response.json();
  });
  await page.locator(".demo-answer .citation-row-link").first().click();
  const demoHighlight = page.locator(".demo-document mark.exact-highlight");
  await demoHighlight.waitFor({ state: "visible", timeout: 30000 });
  checks.demo_exact_citation = (await demoHighlight.textContent()) === ask.citations[0].quote;

  const storage = await page.evaluate(() => ({
    local: window.localStorage.length,
    session: window.sessionStorage.length,
  }));
  checks.empty_browser_storage = storage.local === 0 && storage.session === 0;

  const routes = [
    ["/", 320],
    ["/", 375],
    ["/", 1440],
    [`/spaces/${workspaceId}/materials`, 320],
    [`/spaces/${workspaceId}/materials`, 375],
    [`/spaces/${workspaceId}/materials`, 1440],
    [`/spaces/${workspaceId}/research`, 375],
    [`/spaces/${workspaceId}/compare?report=${reportId}`, 375],
    [`/spaces/${workspaceId}/runs`, 375],
    ["/demo", 375],
  ];
  for (const [route, width] of routes) {
    await page.setViewportSize({ width, height: width === 1440 ? 900 : 800 });
    await page.goto(route, { waitUntil: "networkidle" });
    await page.waitForSelector("html.is-ready");
    const result = await page.evaluate(() => ({
      doc: document.documentElement.scrollWidth - window.innerWidth,
      body: document.body.scrollWidth - window.innerWidth,
    }));
    overflow.push({ route, width, doc: result.doc, body: result.body });
  }
  checks.no_horizontal_overflow = overflow.every((item) => item.doc <= 1 && item.body <= 1);
  checks.no_console_errors = consoleErrors.length === 0;
} catch (error) {
  checks.script_error = false;
  consoleErrors.push(`script_error: ${String(error?.message ?? error)}`);
} finally {
  await context.close();
  await browser.close();
}

const passed = Object.values(checks).every(Boolean);
const payload = {
  passed,
  base_url: baseUrl,
  workspace_id: workspaceId,
  report_id: reportId,
  run_id: runId,
  export_filename: exportName,
  export_excerpt: exportText.slice(0, 400),
  citation_highlight_excerpt: highlighted.slice(0, 160),
  checks,
  console_errors: consoleErrors,
  overflow,
  screenshots,
};
const reportPath = path.join(evidenceDir, "s09-ui-trial.json");
writeFileSync(reportPath, `${JSON.stringify(payload, null, 2)}\n`, "utf8");
console.log(JSON.stringify({ passed, report: reportPath, checks, console_errors: consoleErrors }));
process.exit(passed ? 0 : 1);
