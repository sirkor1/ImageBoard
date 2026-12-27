import { expect, test, type Page } from "@playwright/test";

const api = "**/api/communities";
const id = "44bd7c17-028e-430f-ad03-3741750bafbf";
const path = `/communities/${id}`;
const fields = { name: "Книжный клуб", rules: "Обсуждайте книги.\nПредупреждайте о спойлерах." };

test.beforeEach(async ({ page }) => {
  await page.route(`${api}/${id}/membership`, (route) => route.fulfill({ status: 401 }));
});

async function fillForm(page: Page) {
  await page.getByLabel("Название").fill(fields.name);
  await page.getByLabel("Правила сообщества").fill(fields.rules);
}

test("после входа двойное нажатие создаёт одно сообщество и открывает публичную страницу", async ({ page }) => {
  const user = { userId: "052360a7-2e6a-4a2e-8e17-dacfbce1b594", username: "test_reader" };
  await page.route("**/api/identity/session", (route) => route.fulfill({ json: user }));
  await page.route(`**/api/users/${user.userId}/profile`, (route) =>
    route.fulfill({ json: { ...user, displayName: "Читатель", bio: null } }));
  let submissions = 0;
  const response = Promise.withResolvers<void>();
  await page.route(api, async (route) => {
    submissions++;
    expect(route.request().method()).toBe("POST");
    expect(route.request().postDataJSON()).toEqual(fields);
    await response.promise;
    await route.fulfill({ status: 201, json: { id } });
  });
  await page.route(`${api}/${id}`, (route) => route.fulfill({ json: { id, ...fields } }));

  await page.goto("/login");
  await page.getByRole("link", { name: "Создать сообщество" }).click();
  await expect(page).toHaveURL("/communities/new");
  await fillForm(page);
  await page.getByRole("button", { name: "Создать сообщество" }).dblclick();
  await expect(page.getByRole("button", { name: "Создаём…" })).toBeDisabled();
  response.resolve();
  await expect(page).toHaveURL(path);
  await expect(page.getByRole("heading", { name: fields.name })).toBeVisible();
  await expect(page.getByText(fields.rules)).toBeVisible();
  await page.reload();
  await expect(page.getByRole("heading", { name: fields.name })).toBeVisible();
  expect(submissions).toBe(1);
});

for (const [status, message] of [
  [400, "Проверьте название и правила"],
  [401, "войдите в аккаунт"],
  [409, "Это название уже занято"],
  [500, "Не удалось создать сообщество"],
] as const) {
  test(`ошибка ${status} сохраняет ввод и не повторяет отправку`, async ({ page }) => {
    let submissions = 0;
    await page.route(api, (route) => {
      submissions++;
      return route.fulfill({ status });
    });
    await page.goto("/communities/new");
    await fillForm(page);
    const submit = page.getByRole("button", { name: "Создать сообщество" });
    await submit.click();
    const alert = page.getByRole("main").getByRole("alert");
    await expect(alert).toContainText(message);
    if (status === 409) {
      await expect(page.getByLabel("Название")).toHaveAccessibleDescription(/Это название уже занято/);
      await expect(page.getByLabel("Название")).toHaveAttribute("aria-invalid", "true");
    }
    if (status === 401) await expect(alert.getByRole("link")).toHaveAttribute("href", "/login");
    await expect(page.getByLabel("Название")).toHaveValue(fields.name);
    await expect(page.getByLabel("Правила сообщества")).toHaveValue(fields.rules);
    await expect(submit).toBeEnabled();
    expect(submissions).toBe(1);
  });
}

test("пробельные правила и невидимое название отклоняются до отправки", async ({ page }) => {
  let submissions = 0;
  await page.route(api, (route) => {
    submissions++;
    return route.fulfill({ status: 400 });
  });
  await page.goto("/communities/new");
  await page.getByLabel("Название").fill(fields.name);
  await page.getByLabel("Правила сообщества").fill("   ");
  await page.getByRole("button", { name: "Создать сообщество" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("Оба поля обязательны");
  await page.getByLabel("Название").fill("\u200B\uFEFF");
  await page.getByLabel("Правила сообщества").fill(fields.rules);
  await page.getByRole("button", { name: "Создать сообщество" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("Оба поля обязательны");
  expect(submissions).toBe(0);
});

test("по прямой ссылке можно повторить чтение без сессии и увидеть правила как текст", async ({ page, context, baseURL }) => {
  await context.addCookies([{ name: "ImageBoard.Session", value: "test", url: baseURL! }]);
  const community = { id, name: "Я".repeat(100), rules: "<b>Правило</b>\n" + "А".repeat(500) };
  let failed = true;
  await page.route(`${api}/${id}`, async (route) => {
    expect(route.request().method()).toBe("GET");
    expect(await route.request().headerValue("cookie")).toBeNull();
    await route.fulfill(failed ? { status: 503 } : { json: community });
  });
  await page.goto(path);
  await expect(page.getByRole("main").getByRole("alert")).toContainText("Не удалось загрузить");
  failed = false;
  await page.getByRole("button", { name: "Попробовать ещё раз" }).click();
  await expect(page.getByRole("heading", { name: community.name })).toBeVisible();
  await expect(page.getByText(community.rules)).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("при обрыве тела ответа 201 открывает сообщество по Location без повторного POST", async ({ page }) => {
  let submissions = 0;
  await page.route(api, (route) => {
    submissions++;
    return route.fulfill({
      status: 201,
      headers: { Location: `https://api.example.test/api/communities/${id}` },
      body: "{",
    });
  });
  await page.route(`${api}/${id}`, (route) => route.fulfill({ json: { id, ...fields } }));
  await page.goto("/communities/new");
  await fillForm(page);
  await page.getByRole("button", { name: "Создать сообщество" }).click();
  await expect(page).toHaveURL(path);
  await expect(page.getByRole("heading", { name: fields.name })).toBeVisible();
  expect(submissions).toBe(1);
});

test("201 без идентификатора не отправляет на ошибочный адрес и не предлагает создать копию", async ({ page }) => {
  await page.route(api, (route) => route.fulfill({ status: 201, json: {} }));
  await page.route(`${api}/*`, (route) => route.fulfill({ status: 404 }));
  await page.goto("/communities/new");
  await fillForm(page);
  await page.getByRole("button", { name: "Создать сообщество" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("Сообщество создано");
  await expect(page).toHaveURL("/communities/new");
  await expect(page.getByLabel("Название")).toHaveValue(fields.name);
  await expect(page.getByLabel("Правила сообщества")).toHaveValue(fields.rules);
  await expect(page.getByLabel("Название")).not.toBeEditable();
  await expect(page.getByRole("button", { name: "Создать сообщество" })).toHaveCount(0);
});

test("неполный ответ и данные другого сообщества не отображаются как успешная загрузка", async ({ page }) => {
  let body: object = { id, name: fields.name };
  await page.route(`${api}/${id}`, (route) => route.fulfill({ json: body }));
  await page.goto(path);
  const retry = page.getByRole("button", { name: "Попробовать ещё раз" });
  await expect(retry).toBeVisible();
  body = { id: "2f9fdab1-382d-423a-b9d3-a57c424c728f", ...fields };
  await retry.click();
  await expect(retry).toBeVisible();
  await expect(page.getByRole("heading", { name: fields.name })).toHaveCount(0);
  body = { id, ...fields };
  await retry.click();
  await expect(page.getByRole("heading", { name: fields.name })).toBeVisible();
  await expect(page.getByText(fields.rules)).toBeVisible();
});

test("для отсутствующего сообщества показано отдельное сообщение", async ({ page }) => {
  await page.route(`${api}/${id}`, (route) => route.fulfill({ status: 404 }));
  await page.goto(path);
  await expect(page.getByRole("heading", { name: "Сообщество не найдено" })).toBeVisible();
});
