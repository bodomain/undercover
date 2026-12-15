import { join } from "node:path";
import { defineConfig } from "@playwright/test";

const outputDir = join(import.meta.dirname, "e2e", "test-results");
const backend = "http://127.0.0.1:8010";
const dashboard = "http://127.0.0.1:5180";

export default defineConfig({
  testDir: "e2e",
  outputDir,
  reporter: "list",
  use: { baseURL: dashboard },
  webServer: [
    {
      command: "uv run -m uvicorn backend.main:app --port 8010",
      url: `${backend}/api/health`,
      env: { UNDERCOVER_DB_PATH: join(outputDir, "pilot.sqlite3") },
    },
    {
      command: "npx vite dashboard --host 127.0.0.1 --port 5180 --strictPort",
      url: dashboard,
      env: { UNDERCOVER_API_URL: backend },
    },
  ],
});
