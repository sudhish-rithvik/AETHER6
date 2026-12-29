import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { defineConfig } from "@playwright/test";

const PORT = 8017;
const HOST = `http://127.0.0.1:${PORT}`;
const DATA = mkdtempSync(join(tmpdir(), "aether6-e2e-"));

// Tests drive the real server with the built interface, and never touch the user's database
export default defineConfig({
  testDir: "e2e",
  workers: 1, // the server runs one simulation at a time
  timeout: 40_000,
  use: {
    baseURL: HOST,
    // Uses the installed Google Chrome; set AETHER6_E2E_CHANNEL= to use Playwright's own browser
    channel: process.env.AETHER6_E2E_CHANNEL ?? "chrome",
    viewport: { width: 1440, height: 900 },
  },
  webServer: {
    command: "uv run --no-sync aether6 serve",
    cwd: "..",
    url: `${HOST}/api/simulation/status`,
    env: {
      AETHER6_PORT: String(PORT),
      AETHER6_DATABASE: join(DATA, "test.db"),
      AETHER6_EXPERIMENTS: join(DATA, "experiments"),
      AETHER6_EXPERIMENT_JOBS: "2",
    },
  },
});
