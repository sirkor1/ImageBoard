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

test("шапка сохраняет ссылки и порядок фокуса на всех маршрутах", async ({ page }) => {
  const id = "30000000-0000-4000-8000-000000000001";
  await page.route("**/api/**", route => route.fulfill({ status: 404 }));
  for (const path of ["/feed/fresh", "/feed/hot", "/register", "/login", "/users/" + id, "/posts/new", "/posts/" + id,
    "/communities/new", "/communities/" + id, "/moderation"]) {
    await page.goto(path);
    const header = page.getByRole("banner");
    await expect(header).toHaveCount(1);
    const nav = header.getByRole("navigation", { name: "Основная навигация" });
    const feed = nav.getByRole("link", { name: "Свежее" });
    await expect(feed).toHaveAttribute("href", "/feed/fresh");
    if (path === "/feed/fresh") await expect(feed).toHaveAttribute("aria-current", "page");
    await page.keyboard.press("Tab");
    await expect(feed).toBeFocused();
    const hot = nav.getByRole("link", { name: "Горячее" });
    if (path.startsWith("/feed/")) {
      await page.keyboard.press("Tab");
      await expect(hot).toBeFocused();
      await expect(hot).toHaveAttribute("href", "/feed/hot");
      if (path === "/feed/hot") await expect(hot).toHaveAttribute("aria-current", "page");
    } else {
      await expect(hot).toHaveCount(0);
    }
    const account = nav.getByRole("link", { name: "Мой аккаунт" });
    if (path === "/register" || path === "/login" || path.startsWith("/users/")) {
      await expect(account).toHaveCount(0);
    } else {
      await page.keyboard.press("Tab");
      await expect(account).toBeFocused();
      await expect(account).toHaveAttribute("href", "/login");
    }
    await page.setViewportSize({ width: 320, height: 640 });
    await page.locator("html").evaluate(root => { root.style.fontSize = "150%"; });
    expect(await header.evaluate(el => el.scrollWidth <= innerWidth)).toBe(true);
    expect((await feed.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  }
});

test("формы при 320 px и 200% сохраняют подписи и доступные действия без прокрутки по горизонтали", async ({ page }) => {
  await page.route("**/api/identity/session", route => route.fulfill({ status: 401 }));
  await page.setViewportSize({ width: 320, height: 680 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  for (const path of ["/", "/login", "/communities/new"]) {
    if (path === "/communities/new") {
      await page.route("**/api/identity/session", route => route.fulfill({
        json: { userId: "30000000-0000-4000-8000-000000000001", username: "owner" },
      }));
    }
    await page.goto(path);
    if (path === "/") await expect(page).toHaveURL("/register");
    await page.addStyleTag({ content: ":root { font-size: 200% }" });
    const form = page.locator("form");
    await expect(form.getByRole("button")).toBeEnabled();
    await expect(form.getByRole("textbox").first()).toHaveAccessibleName(/.+/);
    expect(await page.evaluate(() => document.getAnimations().length)).toBe(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
  }
});
