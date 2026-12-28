import { defineConfig } from "@playwright/test";

// Runs against a started installation in demonstration mode; see docs/DEVELOPMENT.md.
export default defineConfig({
  testDir: "e2e",
  timeout: 15 * 60_000,
  expect: { timeout: 20_000 },
  use: { baseURL: process.env.DASHBOARD_URL ?? "http://localhost:3000", channel: process.env.BROWSER_CHANNEL, trace: "retain-on-failure" },
});
