import { defineConfig, devices } from "@playwright/test";

const baseURL = "http://127.0.0.1:3189";

export default defineConfig({
  testMatch: "screens.spec.ts",
  outputDir: "../test-results/visual",
  snapshotPathTemplate: "{testDir}/screens/{projectName}/{arg}{ext}",
  updateSnapshots: "none",
  expect: {
    toHaveScreenshot: {
      animations: "disabled",
      scale: "css",
      // На скруглениях Chromium иногда меняет канал на 1–2 единицы из 255.
      threshold: 0.02,
      maxDiffPixels: 0,
    },
  },
  use: { baseURL, locale: "ru-RU", timezoneId: "Europe/Moscow", reducedMotion: "reduce" },
  projects: [
    { name: "desktop", use: devices["Desktop Chrome"] },
    { name: "mobile", use: devices["Pixel 7"] },
  ],
  webServer: {
    command: "npm run start -- --hostname 127.0.0.1 --port 3189",
    cwd: "..",
    url: baseURL + "/register",
  },
});
