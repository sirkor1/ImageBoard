import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";

test("базовая шкала соответствует DESIGN.md, действие и фокус различимы", async ({ page }) => {
  await page.goto("/register");
  const values = await page.locator("html").evaluate(root => {
    const css = getComputedStyle(root);
    return Object.fromEntries([...css].filter(key => key.startsWith("--")).map(key => [key, css.getPropertyValue(key).trim()]));
  });
  const doc = readFileSync("DESIGN.md", "utf8");
  const rows = [...doc.matchAll(/^\| `(--[\w-]+)` \| `([^`]+)`/gm)];
  expect(rows.length).toBeGreaterThan(20);
  // Сборщик сокращает шестнадцатеричные цвета и дроби.
  const normalize = (s: string) => s.replace(/^#([0-9a-f])([0-9a-f])([0-9a-f])$/, "#$1$1$2$2$3$3").replace(/^0\./, ".");
  for (const [, key, value] of rows) {
    const narrow = page.viewportSize()!.width <= 672;
    const mobile = key === "--title" ? "2rem" : key === "--text-reading" ? "1.125rem" : undefined;
    expect(normalize(values[key] ?? ""), key).toBe(normalize(narrow && mobile ? mobile : value));
  }
  const action = page.getByRole("button", { name: "Зарегистрироваться" });
  await expect(action).toHaveCSS("background-color", "rgb(0, 100, 79)");
  await page.keyboard.press("Tab");
  await expect(page.locator(":focus")).toHaveCSS("outline-color", "rgb(139, 61, 185)");
  await page.locator("html").evaluate(root => {
    root.style.setProperty("--action", "red");
    root.style.setProperty("--step", "5px");
    root.style.fontSize = "150%";
  });
  await expect(action).toHaveCSS("background-color", "rgb(255, 0, 0)");
  await expect(page.locator(".field").first()).toHaveCSS("gap", "10px");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});
