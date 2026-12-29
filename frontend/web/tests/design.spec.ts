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
  const viewport = page.viewportSize()!;
  await page.route("**/api/**", route => route.fulfill({ status: 404 }));
  for (const path of ["/", "/feed/fresh", "/feed/hot", "/register", "/login", "/users/" + id, "/posts/new", "/posts/" + id,
    "/communities/new", "/communities/" + id, "/moderation", "/history", "/settings/ignored-tags", "/tags/test"]) {
    await page.setViewportSize(viewport);
    await page.goto(path);
    const header = page.getByRole("banner");
    await expect(header).toHaveCount(1);
    const nav = header.getByRole("navigation", { name: "Основная навигация" });
    const brand = header.getByRole("link", { name: "ImageBoard" });
    await expect(brand).toHaveAttribute("href", "/feed/hot");
    await page.keyboard.press("Tab");
    await expect(brand).toBeFocused();
    const feed = nav.getByRole("link", { name: "Свежее" });
    await expect(feed).toHaveAttribute("href", "/feed/fresh");
    if (path === "/feed/fresh") await expect(feed).toHaveAttribute("aria-current", "page");
    await page.keyboard.press("Tab");
    await expect(feed).toBeFocused();
    const hot = nav.getByRole("link", { name: "Горячее" });
    await page.keyboard.press("Tab");
    await expect(hot).toBeFocused();
    await expect(hot).toHaveAttribute("href", "/feed/hot");
    if (path === "/" || path === "/feed/hot") await expect(hot).toHaveAttribute("aria-current", "page");
    await expect(nav.locator('[aria-current="page"]')).toHaveCount(path === "/" || path.startsWith("/feed/") ? 1 : 0);
    const account = nav.locator('a[href="/login"]');
    if (path === "/register" || path === "/login" || path.startsWith("/users/")) {
      await expect(account).toHaveCount(0);
    } else {
      await page.keyboard.press("Tab");
      await expect(account).toBeFocused();
      await expect(account).toHaveAttribute("href", "/login");
      await expect(account).toHaveText("Войти");
    }
    await page.setViewportSize({ width: 320, height: 640 });
    await page.locator("html").evaluate(root => { root.style.fontSize = "150%"; });
    expect(await header.evaluate(el => el.scrollWidth <= innerWidth)).toBe(true);
    expect((await feed.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  }
});

test("логотип и название возвращают в Горячее со страницы регистрации", async ({ page }) => {
  await page.route("**/api/**", route => route.fulfill({ status: 401 }));
  await page.goto("/register");
  await page.getByRole("link", { name: "ImageBoard" }).click();
  await expect(page).toHaveURL("/feed/hot");
  await expect(page.getByRole("heading", { name: "Горячее" })).toBeVisible();
});

test("шапка ленты учитывает вход и истечение сессии без отдельного запроса", async ({ page }) => {
  let reader = "30000000-0000-4000-8000-000000000001";
  let reads = 0;
  await page.route("**/api/identity/session", route => {
    reads++;
    return route.fulfill({ status: 401 });
  });
  await page.route("**/api/feed/hot", route => route.fulfill({
    headers: { "X-Reading-User-Id": reader }, json: { items: [], nextCursor: null },
  }));
  await page.goto("/");
  const header = page.getByRole("banner");
  await expect(header.getByRole("link", { name: "Мой аккаунт" })).toHaveAttribute("href", "/login");
  const signedInHeight = (await header.boundingBox())!.height;
  reader = "guest";
  await page.reload();
  await expect(page.getByText("Здесь пока нет постов.")).toBeVisible();
  await expect(header.getByRole("link", { name: "Войти" })).toHaveAttribute("href", "/login");
  await expect(header.getByRole("link", { name: "Мой аккаунт" })).toHaveCount(0);
  expect((await header.boundingBox())!.height).toBe(signedInHeight);
  expect(reads).toBe(0);
});

test("после выхода и сбоя обновления ленты шапка не использует прежнюю сессию", async ({ page }) => {
  let failed = false;
  await page.route("**/api/feed/hot", route => route.fulfill(failed ? { status: 503 } : {
    headers: { "X-Reading-User-Id": "30000000-0000-4000-8000-000000000001" },
    json: { items: [], nextCursor: null },
  }));
  await page.goto("/feed/hot");
  const account = page.getByRole("banner").locator('a[href="/login"]');
  await expect(account).toHaveText("Мой аккаунт");
  failed = true;
  await page.evaluate(() => new BroadcastChannel("imageboard.account").postMessage("session"));
  await expect(page.getByText("Не удалось загрузить ленту.")).toBeVisible();
  await expect(account).toHaveText("Войти");
  failed = false;
  await page.getByRole("button", { name: "Попробовать ещё раз" }).click();
  await expect(account).toHaveText("Мой аккаунт");
});

test("формы при 320 px и 200% сохраняют подписи и доступные действия без прокрутки по горизонтали", async ({ page }) => {
  await page.route("**/api/identity/session", route => route.fulfill({ status: 401 }));
  await page.setViewportSize({ width: 320, height: 680 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  for (const path of ["/register", "/login", "/communities/new"]) {
    if (path === "/communities/new") {
      await page.route("**/api/identity/session", route => route.fulfill({
        json: { userId: "30000000-0000-4000-8000-000000000001", username: "owner" },
      }));
    }
    await page.goto(path);
    await page.addStyleTag({ content: ":root { font-size: 200% }" });
    const form = page.locator("form");
    await expect(form.getByRole("button")).toBeEnabled();
    await expect(form.getByRole("textbox").first()).toHaveAccessibleName(/.+/);
    expect(await page.evaluate(() => document.getAnimations().length)).toBe(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
  }
});
