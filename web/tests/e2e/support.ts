import { expect, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import { createHash, randomUUID } from "node:crypto";
import { mkdirSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
export const repoRoot = resolve(here, "../../..");
export const artifactDir =
  process.env.SCOUT_E2E_ARTIFACT_DIR ?? resolve(repoRoot, "reviews/S09/evidence/playwright");

export interface FixtureDocument {
  key: string;
  kind: "vacancy" | "resume" | "project" | "course" | "note";
  title: string;
  content: string;
  metadata: Record<string, unknown>;
}

export interface FixtureFile {
  title: string;
  documents: FixtureDocument[];
}

export interface ExpectedSkill {
  skill_id: string;
  skill_label: string;
  required_count: number;
  preferred_count: number;
  ambiguous_count: number;
  alternative_count: number;
  conflict_count: number;
  review_required_mentions: number;
  required_share: number;
  preferred_share: number;
  ambiguous_share: number;
  profile_status: string;
  learning_only_count: number;
}

export interface ExpectedConflict {
  skill_id: string;
  skill_label: string;
  conflict_priorities: string[];
  effective_priority: string;
  source_key: string;
}

export interface ExpectedFile {
  sample_n: number;
  matched_sources: number;
  matched_unique_documents: number;
  duplicates_removed: number;
  unrecognized_unique_documents: number;
  conflict_count: number;
  conflicts: ExpectedConflict[];
  skills: ExpectedSkill[];
  alternative_groups: Array<{ skills: string[]; priority: string; quote: string; source_key: string }>;
  profile_classifications: Record<string, string | number>;
}

export function loadFixture(): FixtureFile {
  return JSON.parse(
    readFileSync(resolve(repoRoot, "reviews/S09/evidence/manual-10-vacancies.fixture.json"), "utf8"),
  ) as FixtureFile;
}

export function loadExpectations(): ExpectedFile {
  return JSON.parse(
    readFileSync(resolve(repoRoot, "reviews/S09/evidence/manual-10-vacancies.expected.json"), "utf8"),
  ) as ExpectedFile;
}

export function artifactPath(name: string): string {
  const path = resolve(artifactDir, name);
  mkdirSync(dirname(path), { recursive: true });
  return path;
}

export async function screenshot(page: Page, name: string): Promise<void> {
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: artifactPath(name), fullPage: false });
}

export function expectedShare(value: number): string {
  const percent = value * 100;
  const rounded =
    Math.abs(percent - Math.round(percent)) < 0.05 ? Math.round(percent) : Math.round(percent * 10) / 10;
  return `${rounded}%`;
}

export function profileStatusLabel(status: string): string {
  return status === "confirmed" ? "Confirmed" : "Not confirmed";
}

export function watchConsole(page: Page, expectedError?: (url: string, text: string) => boolean): string[] {
  const errors: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error" && !expectedError?.(message.location().url, message.text())) {
      errors.push(`console: ${message.text()}`);
    }
  });
  page.on("pageerror", (error) => {
    errors.push(`pageerror: ${error.message}`);
  });
  return errors;
}

export interface SeededWorkspace {
  spaceId: string;
  reportId: string;
  sourceIds: Record<string, string>;
}

export async function seedManualFixture(request: APIRequestContext): Promise<SeededWorkspace> {
  const fixture = loadFixture();
  const spaceResponse = await request.post("/api/v1/spaces", {
    data: { title: `S09 manual ten ${randomUUID().slice(0, 8)}`, template: "career_intelligence" },
  });
  expect(spaceResponse.status()).toBe(201);
  const spaceId = (await spaceResponse.json()).id as string;
  const jobs: Array<{ key: string; jobId: string }> = [];
  for (const doc of fixture.documents) {
    const response = await request.post(`/api/v1/spaces/${spaceId}/sources`, {
      headers: { "Idempotency-Key": randomUUID() },
      data: {
        kind: doc.kind,
        title: doc.title,
        content: doc.content,
        metadata: doc.metadata,
        source_uri: `synthetic://manual/${doc.key}`,
      },
    });
    expect(response.status()).toBe(202);
    const body = await response.json();
    jobs.push({ key: doc.key, jobId: body.job_id });
  }
  const sourceIds: Record<string, string> = {};
  const pending = new Set(jobs.map((item) => item.key));
  const byKey = new Map(jobs.map((item) => [item.key, item.jobId]));
  const deadline = Date.now() + 90_000;
  while (pending.size > 0) {
    if (Date.now() > deadline) throw new Error(`Jobs did not finish: ${[...pending].join(", ")}`);
    for (const key of [...pending]) {
      const jobId = byKey.get(key)!;
      const response = await request.get(`/api/v1/jobs/${jobId}`);
      expect(response.status()).toBe(200);
      const job = await response.json();
      if (job.stage === "ready") {
        sourceIds[key] = job.source_id;
        pending.delete(key);
      } else if (job.stage === "failed" || job.stage === "cancelled") {
        throw new Error(`Job ${key} ended ${job.stage}: ${job.error_code ?? job.reason ?? ""}`);
      }
    }
    if (pending.size > 0) await new Promise((resolvePromise) => setTimeout(resolvePromise, 250));
  }
  const reportResponse = await request.post(`/api/v1/spaces/${spaceId}/career-reports`, {
    headers: { "Idempotency-Key": randomUUID() },
    data: {},
  });
  expect(reportResponse.status()).toBe(201);
  const report = await reportResponse.json();
  return { spaceId, reportId: report.report_id as string, sourceIds };
}

export function stableIdempotencyKey(seed: string): string {
  const hex = createHash("sha256").update(seed).digest("hex");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20, 32)}`;
}

export async function expectNoHorizontalOverflow(page: Page): Promise<void> {
  const result = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    bodyScrollWidth: document.body.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  expect(result.scrollWidth, `document scrollWidth ${result.scrollWidth} > innerWidth ${result.innerWidth}`).toBeLessThanOrEqual(
    result.innerWidth + 1,
  );
  expect(result.bodyScrollWidth, `body scrollWidth ${result.bodyScrollWidth} > innerWidth ${result.innerWidth}`).toBeLessThanOrEqual(
    result.innerWidth + 1,
  );
}

export async function rowByText(locator: Locator, text: string): Promise<Locator> {
  return locator.filter({ hasText: text }).first();
}

export async function waitForReadyJob(page: Page, timeout = 60_000): Promise<void> {
  await expect(page.getByText("Version published and indexed").or(page.getByText("Ready", { exact: true })).first()).toBeVisible({
    timeout,
  });
}
