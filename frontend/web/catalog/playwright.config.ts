import { defineConfig, devices } from "@playwright/test";

const baseURL = "http://127.0.0.1:3188";

export default defineConfig({
  testMatch: "catalog.spec.ts",
  use: { baseURL },
  projects: [
    { name: "desktop", use: devices["Desktop Chrome"] },
    { name: "mobile", use: devices["Pixel 7"] },
  ],
  webServer: { command: "npm run catalog -- --port 3188", cwd: "..", url: baseURL },
});
