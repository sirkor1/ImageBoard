import { defineConfig, devices } from "@playwright/test";

const baseURL = "http://127.0.0.1:3190";

export default defineConfig({
  testMatch: "smoke.spec.ts",
  outputDir: "../test-results/production",
  reporter: [["list"], ["../tools/required-tests.ts"]],
  forbidOnly: !!process.env.CI,
  use: { baseURL },
  projects: [
    { name: "desktop", use: devices["Desktop Chrome"] },
    { name: "mobile", use: devices["Pixel 7"] },
  ],
  webServer: {
    command: "npm run start -- --hostname 127.0.0.1 --port 3190",
    cwd: "..",
    env: { IMAGEBOARD_API_URL: "http://127.0.0.1:1" },
    url: baseURL + "/register",
  },
});
