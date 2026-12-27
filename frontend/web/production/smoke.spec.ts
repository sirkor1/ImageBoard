import { expect, test } from "@playwright/test";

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
