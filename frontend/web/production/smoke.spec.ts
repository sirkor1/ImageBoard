import { expect, test } from "@playwright/test";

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
  await page.route("**/api/feed/hot", route => route.fulfill({ json: { items: [], nextCursor: null } }));
  const response = await page.goto("/");
  expect(response?.status()).toBe(200);
  expect(response?.request().redirectedFrom()).toBeNull();
  expect(await response!.text()).toContain("<h1>Горячее</h1>");
  await expect(page).toHaveTitle("Горячее · ImageBoard");
  await expect(page.getByText("Здесь пока нет постов.")).toBeVisible();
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
