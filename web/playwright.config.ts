import { defineConfig } from "@playwright/test";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const webDir = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(webDir, "..");
const externalBaseUrl = process.env.SCOUT_E2E_BASE_URL;
const port = Number(process.env.SCOUT_E2E_PORT ?? "3850");
const baseURL = externalBaseUrl ?? `http://127.0.0.1:${port}`;

export default defineConfig({
  testDir: "./tests/e2e",
  fullyParallel: false,
  workers: 1,
  timeout: 180_000,
  expect: { timeout: 15_000 },
  retries: 0,
  reporter: [["list"], ["json", { outputFile: resolve(repoRoot, ".local/s09-e2e/playwright-report.json") }]],
  use: {
    baseURL,
    browserName: "chromium",
    channel: "msedge",
    viewport: { width: 1440, height: 900 },
    actionTimeout: 15_000,
    navigationTimeout: 30_000,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  webServer: externalBaseUrl
    ? undefined
    : {
        command: "uv run python scripts/s09_e2e_server.py",
        cwd: repoRoot,
        url: `${baseURL}/api/v1/health/ready`,
        reuseExistingServer: false,
        timeout: 120_000,
        stdout: "pipe",
        stderr: "pipe",
      },
});
