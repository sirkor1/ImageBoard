import { expect, test } from "@playwright/test";
import { mockRatings } from "./mock-ratings";

const me = { userId: "052360a7-2e6a-4a2e-8e17-dacfbce1b594", username: "reader" };
const ignored = "**/api/me/ignored-tags";

test.beforeEach(mockRatings);

test("изменение в карточке обновляет ленту, выход возвращает гостевую выдачу", async ({ page }) => {
  let hidden = false;
  let guest = false;
  const post = { id: "17f0ac13-e458-44bc-9702-0ae200011630", publishedAt: "2026-12-26T07:35:00Z",
    author: { ...me, displayName: "Автор" }, preview: "Развязка", community: null, tags: ["кино", "спойлеры"] };
  await page.route("**/api/identity/session", route => route.fulfill(guest ? { status: 401 } : { json: me }));
  await page.route("**/api/feed/fresh", route => route.fulfill({ json: { items: hidden && !guest ? [] : [post], nextCursor: null } }));
  await page.route(ignored, route => route.fulfill({ json: hidden ? ["спойлеры"] : [] }));
  await page.route(ignored + "/*", route => {
    hidden = true;
    return route.fulfill({ status: 204 });
  });
  await page.goto("/feed/fresh");
  const button = page.getByRole("button", { name: "Игнорировать в лентах #спойлеры" });
  await expect(button).toBeVisible();
  await button.press("Enter");
  await expect(page.getByText("Новых публикаций нет")).toBeVisible();
  guest = true;
  await page.evaluate(() => new BroadcastChannel("imageboard.account").postMessage("session"));
  await expect(page.getByText("Развязка")).toBeVisible();
  await expect(button).not.toBeVisible();
});

test("игнор с клавиатуры сохраняется при переходе и при отказе удаления", async ({ page }) => {
  let signedIn = true;
  let tags: string[] = [];
  let denied = true;
  await page.route("**/api/identity/session", route =>
    route.fulfill(signedIn ? { json: me } : { status: 401 }));
  await page.route(ignored, route => route.fulfill({ json: tags }));
  await page.route(ignored + "/*", route => {
    const key = decodeURIComponent(new URL(route.request().url()).pathname.split("/").at(-1)!);
    if (route.request().method() === "PUT") tags = [key];
    else if (denied) return route.fulfill({ status: 500 });
    else tags = [];
    return route.fulfill({ status: 204 });
  });
  await page.route("**/api/posts/by-tag?*", route => route.fulfill({ json: { tag: "научная-фантастика", items: [], nextCursor: null } }));
  await page.goto("/settings/ignored-tags");
  const input = page.getByLabel("Добавить тег");
  await expect(input).toBeVisible();
  await input.fill("#Научная Фантастика");
  await input.press("Enter");
  await page.getByRole("link", { name: "#научная-фантастика" }).press("Enter");
  await expect(page.getByText("Постов с этим тегом пока нет")).toBeVisible();
  const remove = page.getByRole("button", { name: /Перестать игнорировать/ });
  await remove.press("Enter");
  await expect(page.getByRole("main").getByRole("alert")).toContainText("не сохранено");
  await expect(remove).toBeEnabled();
  denied = false;
  await remove.click();
  await expect(page.getByRole("button", { name: /Игнорировать в лентах/ })).toBeVisible();
  await page.goBack();
  await expect(page.getByText("Список пуст.")).toBeVisible();
  signedIn = false;
  await page.evaluate(() => new BroadcastChannel("imageboard.account").postMessage("session"));
  await expect(input).not.toBeVisible();
  await expect(page.getByRole("main").getByRole("link", { name: "Войти", exact: true })).toBeVisible();
});

test("ошибка чтения настроек не мешает чтению и допускает повтор на странице темы", async ({ page }) => {
  let failed = true;
  await page.route("**/api/identity/session", route => route.fulfill({ json: me }));
  await page.route(ignored, route => route.fulfill(failed ? { status: 500 } : { json: ["кино"] }));
  const post = { id: "17f0ac13-e458-44bc-9702-0ae200011630", publishedAt: "2026-12-26T07:35:00Z",
    author: { ...me, displayName: "Автор" }, preview: "Развязка", community: null, tags: ["кино"] };
  for (const url of ["**/api/feed/fresh", "**/api/posts/by-tag?*"])
    await page.route(url, route => route.fulfill({ json: { tag: url.includes("by-tag") ? "кино" : undefined, items: [post], nextCursor: null } }));
  const read = page.waitForResponse(response => response.url().endsWith("/api/me/ignored-tags"));
  await page.goto("/feed/fresh");
  await read;
  const retry = page.getByRole("button", { name: "Загрузить настройки ещё раз" });
  await expect(page.getByText("Развязка")).toBeVisible();
  await expect(page.getByRole("main").getByRole("alert")).toHaveCount(0);
  await expect(retry).toHaveCount(0);
  await page.getByRole("link", { name: "#кино" }).click();
  await expect(retry).toBeVisible();
  await expect(page.getByText("Развязка")).toBeVisible();
  await expect(page.getByRole("banner").getByRole("link", { name: "Мой аккаунт" })).toBeVisible();
  failed = false;
  await retry.click();
  await expect(page.getByRole("button", { name: "Перестать игнорировать #кино" })).toHaveCount(2);
});

test("профиль скрывает настройки при повторной проверке сессии и её сбое", async ({ page }) => {
  let failed = false;
  const post = { id: "17f0ac13-e458-44bc-9702-0ae200011630", publishedAt: "2026-12-26T07:35:00Z",
    preview: "Развязка", community: null, tags: ["кино"] };
  await page.route("**/api/identity/session", route =>
    route.fulfill(failed ? { status: 500 } : { json: me }));
  await page.route("**/api/votes/post/summary", route => route.fulfill({
    json: { viewerId: me.userId, items: [{ id: post.id, score: 0, choice: 0 }] },
  }));
  await page.route("**/api/users/*/profile", route => route.fulfill({ json: { ...me, displayName: "Автор", bio: null } }));
  await page.route("**/api/posts/author/*", route => route.fulfill({ json: { items: [post], hasMore: false } }));
  await page.route(ignored, route => route.fulfill({ json: ["кино"] }));
  await page.goto(`/users/${me.userId}`);
  const remove = page.getByRole("button", { name: "Перестать игнорировать #кино" });
  await expect(remove).toBeVisible();
  failed = true;
  await page.evaluate(() => new BroadcastChannel("imageboard.account").postMessage("session"));
  await expect(page.getByRole("main").getByText("Не удалось проверить сессию.")).toBeVisible();
  await expect(remove).toHaveCount(0);
  await expect(page.getByText("Развязка")).toBeVisible();
});

test("для прямой ссылки в верхнем регистре применяется ключ из ответа, даже если постов нет", async ({ page }) => {
  await page.route("**/api/identity/session", route => route.fulfill({ json: me }));
  await page.route(ignored, route => route.fulfill({ json: ["кино"] }));
  await page.route("**/api/posts/by-tag?*", route =>
    route.fulfill({ json: { tag: "кино", items: [], nextCursor: null } }));
  await page.goto("/tags/КИНО");
  await expect(page.getByRole("heading", { name: "#кино", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Перестать игнорировать #кино" })).toBeVisible();
});

test("клиент сохраняет ключ сервера при разных версиях Unicode", async ({ page }) => {
  const key = "\u1c89";
  const post = { id: "17f0ac13-e458-44bc-9702-0ae200011630", publishedAt: "2026-12-26T07:35:00Z",
    author: { ...me, displayName: "Автор" }, preview: "Рассказ", community: null, tags: [key] };
  await page.route("**/api/identity/session", route => route.fulfill({ json: me }));
  await page.route("**/api/feed/fresh", route => route.fulfill({ json: { items: [post], nextCursor: null } }));
  await page.route(ignored, route => route.fulfill({ json: [key] }));
  await page.route("**/api/posts/by-tag?*", route =>
    route.fulfill(new URL(route.request().url()).searchParams.get("tag") === key
      ? { json: { tag: key, items: [post], nextCursor: null } } : { status: 400 }));
  await page.goto("/feed/fresh");
  await expect(page.getByRole("button", { name: `Перестать игнорировать #${key}` })).toBeVisible();
  await page.getByRole("link", { name: `#${key}` }).click();
  await expect(page.getByRole("heading", { name: `#${key}` })).toBeVisible();
  await expect(page.getByText("Рассказ")).toBeVisible();
});

test("сигнал другой вкладки во время записи приводит к повторному чтению", async ({ page }) => {
  const tags: string[] = [];
  let release!: () => void;
  const hold = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/api/identity/session", route => route.fulfill({ json: me }));
  await page.route(ignored, route => route.fulfill({ json: tags }));
  await page.route(ignored + "/*", async route => {
    await hold;
    tags.push("кино");
    await route.fulfill({ status: 204 });
  });
  await page.goto("/settings/ignored-tags");
  const input = page.getByLabel("Добавить тег");
  await input.fill("кино");
  const pending = page.waitForRequest(request => request.method() === "PUT");
  await input.press("Enter");
  await pending;
  tags.push("серии");
  await page.evaluate(() => new Promise<void>(resolve => {
    const listener = new BroadcastChannel("imageboard.account");
    listener.onmessage = () => { listener.close(); resolve(); };
    new BroadcastChannel("imageboard.account").postMessage("ignored-tags");
  }));
  release();
  await expect(page.getByRole("link", { name: "#кино" })).toBeVisible();
  await expect(page.getByRole("link", { name: "#серии" })).toBeVisible();
});
