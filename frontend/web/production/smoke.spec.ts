import { createServer } from "node:http";
import { expect, test } from "@playwright/test";

test("HTTP/1.1 оставляет соединение для действия пользователя при зависших просмотрах", async ({ page, baseURL }) => {
  const author = { userId: "00000000-0000-4000-8000-000000000001", displayName: "Автор" };
  const items = Array.from({ length: 10 }, (_, i) => ({
    id: "00000000-0000-4000-8000-00000000001" + i, preview: "Пост " + i,
    publishedAt: "2026-01-02T10:00:00Z", author, community: null, tags: [],
  }));
  let requests = 0;
  let active = 0;
  // Перехват через route.fulfill не занимает соединения браузера. Держим реальные POST открытыми.
  const server = createServer((request, response) => {
    request.resume();
    if (request.url === "/api/reading-history" && request.method === "POST") {
      requests++;
      active++;
      response.on("close", () => { active--; });
      return;
    }
    if (request.url === "/api/feed/fresh") {
      response.setHeader("X-Reading-User-Id", author.userId);
      response.end(JSON.stringify({ items, nextCursor: null }));
      return;
    }
    if (request.url === "/api/identity/session") {
      response.end(JSON.stringify({ userId: author.userId, username: "Reader" }));
      return;
    }
    response.writeHead(404).end();
  });
  await new Promise<void>(resolve => server.listen(0, "127.0.0.1", resolve));
  try {
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("Нет порта HTTP");
    const origin = "http://127.0.0.1:" + address.port;
    // HTML и клиентские модули берём из production-сборки, API остаётся на origin документа.
    await page.route(url => !url.pathname.startsWith("/api/"), async route => {
      const url = new URL(route.request().url());
      await route.fulfill({ response: await route.fetch({ url: baseURL + url.pathname + url.search }) });
    });
    await page.clock.install();
    await page.goto(origin + "/feed/fresh");
    await page.addStyleTag({ content: "article { min-height: 110vh }" });
    const cards = page.locator("article");
    await expect(cards).toHaveCount(10);
    await page.clock.runFor(250);
    for (let i = 1; i <= 8; i++) {
      await cards.nth(i).evaluate(element => element.scrollIntoView());
      await page.clock.runFor(220);
    }
    await expect.poll(() => active).toBe(2);
    await page.getByRole("link", { name: "Мой аккаунт" }).click();
    await expect(page.getByRole("button", { name: "Выйти", exact: true })).toBeVisible();
    expect(active).toBe(2);
    await page.clock.fastForward(5500);
    await expect.poll(() => active).toBe(0);
    expect(requests).toBe(2);
  } finally {
    server.close();
    server.closeAllConnections();
    // Предзагрузка ссылок аккаунта может продолжаться после появления кнопки выхода.
    await page.unrouteAll({ behavior: "wait" });
  }
});

test("недоступность API тем даёт безопасный ответ без личного URL", async ({ request }) => {
  const marker = "private-marker-ignored";
  const malformed = await request.put(`/api/me/ignored-tags/${marker}`, { headers: { "X-Expected-User-Id": "" } });
  expect(malformed.status()).toBe(400);
  const responses = [
    await request.put(`/api/me/ignored-tags/${marker}`),
    await request.delete(`/api/me/ignored-tags/${marker}`),
    await request.get(`/api/posts/by-tag?tag=${marker}&cursor=${marker}`),
    await request.get(`/api/reading-history?cursor=${marker}`),
    await request.post("/api/reading-history", { data: { events: [] } }),
  ];
  for (const response of responses) {
    expect(response.status()).toBe(502);
    expect(response.headers()["cache-control"]).toContain("no-store");
    expect(await response.text()).not.toContain(marker);
  }
});

test("главная отдаёт HTML Горячего без перехода на регистрацию", async ({ page }) => {
  await page.route("**/api/identity/session", route => route.fulfill({ status: 401 }));
  await page.route("**/api/feed/hot", route => route.fulfill({ json: { items: [], nextCursor: null } }));
  const response = await page.goto("/");
  expect(response?.status()).toBe(200);
  expect(response?.request().redirectedFrom()).toBeNull();
  expect(await response!.text()).toContain("<h1>Горячее</h1>");
  await expect(page).toHaveTitle("Горячее · ImageBoard");
  await expect(page.getByText("Здесь пока нет постов.")).toBeVisible();
});

test("шапка, теги и лента без заголовка читателя делят одну проверку сессии на страницу", async ({ page }) => {
  const user = { userId: "30000000-0000-4000-8000-000000000001", username: "reader" };
  const post = {
    id: "30000000-0000-4000-8000-000000000002", preview: "Обзор", publishedAt: "2026-01-02T10:00:00Z",
    author: { userId: user.userId, displayName: "Автор" }, community: null, tags: ["кино"],
  };
  let reads = 0;
  await page.route("**/api/identity/session", route => {
    reads++;
    return route.fulfill({ json: user });
  });
  await page.route("**/api/me/ignored-tags", route => route.fulfill({ json: [] }));
  await page.route("**/api/feed/fresh", route => route.fulfill({ json: { items: [post], nextCursor: null } }));
  await page.route("**/api/posts/by-tag?*", route => route.fulfill({ json: { tag: "кино", items: [], nextCursor: null } }));
  await page.goto("/feed/fresh");
  const account = page.getByRole("banner").getByRole("link", { name: "Мой аккаунт" });
  const ignore = page.getByRole("button", { name: "Игнорировать в лентах #кино" });
  await expect(ignore).toBeVisible();
  await expect(account).toBeVisible();
  const feedReads = reads;
  await page.getByRole("link", { name: "#кино" }).click();
  await expect(page.getByText("Постов с этим тегом пока нет")).toBeVisible();
  await expect(ignore).toBeVisible();
  await expect(account).toBeVisible();
  expect([feedReads, reads - feedReads]).toEqual([1, 1]);
});

test("неверный UUID возвращает 404 и noindex в исходном HTML", async ({ page }) => {
  const calls: string[] = [];
  await page.route("**/api/**", route => {
    calls.push(route.request().url());
    return route.abort();
  });
  const response = await page.goto("/posts/not-a-uuid");
  expect(response?.status()).toBe(404);
  const html = await response!.text();
  // Next.js отдаёт статус и robots сразу, а границу not-found монтирует при гидратации.
  expect(html).toMatch(/<meta name="robots" content="noindex"/);
  await expect(page.getByRole("heading", { name: "Пост недоступен" })).toBeVisible();
  expect(calls).toEqual([]);
});

test("регистрация доступна в HTML, переход ко входу и возврат работают", async ({ page }) => {
  await page.route("**/api/identity/session", route => route.fulfill({ status: 401 }));
  const response = await page.goto("/register");
  expect(response?.status()).toBe(200);
  expect(await response!.text()).toContain("Создать учётную запись</h1>");
  await page.getByRole("link", { name: "Войти" }).press("Enter");
  await expect(page).toHaveURL("/login");
  await expect(page.getByRole("heading", { name: "Вход" })).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL("/register");
  await expect(page.getByRole("heading", { name: "Создать учётную запись" })).toBeVisible();
});
