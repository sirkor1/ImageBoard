import { expect, test, type Page } from "@playwright/test";
import { mockReaderAccess } from "./mock-moderation";

test.beforeEach(mockReaderAccess);

const api = "**/api/communities";
const id = "44bd7c17-028e-430f-ad03-3741750bafbf";
const path = `/communities/${id}`;
const fields = { name: "Книжный клуб", rules: "Обсуждайте книги.\nПредупреждайте о спойлерах." };

test.beforeEach(async ({ page, context }) => {
  await context.route("**/api/posts/community/*", route => route.fulfill({ json: { items: [], hasMore: false } }));
  await page.route("**/api/identity/session", route => route.fulfill({ json: { userId: id, username: "reader" } }));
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
    expect(await route.request().headerValue("X-Expected-User-Id")).toBe(user.userId);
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
  [401, "При отправке сессия была недействительна"],
  [409, "Это название уже занято"],
  [500, "Не удалось создать сообщество"],
] as const) {
  test(`ошибка ${status} сохраняет ввод и не повторяет отправку`, async ({ page }) => {
    let submissions = 0;
    await page.route(api, (route) => {
      submissions++;
      return route.fulfill(status === 409 ? { status, json: { code: "name_taken" } } : { status });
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

test("DVP-114 поздний ответ покинутой формы не переводит со страницы аккаунта", async ({ page }) => {
  const wait = Promise.withResolvers<void>();
  const started = Promise.withResolvers<void>();
  const finished = Promise.withResolvers<void>();
  await page.route("**/api/identity/session", route => route.fulfill({ json: { userId: id, username: "reader" } }));
  await page.route("**/api/users/*/profile", route => route.fulfill({ status: 404 }));
  let memberships = 0;
  await page.route(api + "/*/membership", route => { memberships++; return route.fulfill({ status: 401 }); });
  await page.route(api, async route => {
    started.resolve();
    await wait.promise;
    await route.fulfill({ status: 201, json: { id } });
    finished.resolve();
  });
  await page.goto("/communities/new");
  await fillForm(page);
  await page.getByRole("button", { name: "Создать сообщество" }).press("Enter");
  await started.promise;
  await page.getByRole("link", { name: "Мой аккаунт" }).press("Enter");
  const exit = page.getByRole("button", { name: "Выйти" });
  await exit.focus();
  wait.resolve();
  await finished.promise;
  await page.waitForLoadState("networkidle");
  await expect(page).toHaveURL("/login");
  await expect(exit).toBeFocused();
  expect(memberships).toBe(0);
});

test("DVP-110 ожидание сессии, смена владельца и пропущенный сигнал", async ({ page }) => {
  let viewer = id;
  const sent: (string | null)[] = [];
  let hold = Promise.withResolvers<void>();
  hold.resolve();
  await page.route("**/api/identity/session", async route => {
    await hold.promise;
    await route.fulfill(viewer ? { json: { userId: viewer, username: "owner" } } : { status: 401 });
  });
  await page.route(api, async route => {
    sent.push(await route.request().headerValue("X-Expected-User-Id"));
    await route.fulfill({ status: 409, json: { code: "account_changed" } });
  });
  await page.goto("/communities/new");
  await fillForm(page);
  hold = Promise.withResolvers<void>();
  const check = () => page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await check();
  await expect(page.getByLabel("Название")).toHaveCount(0);
  hold.resolve();
  await expect(page.getByLabel("Правила сообщества")).toHaveValue(fields.rules);
  viewer = "762a74be-68ab-4ce8-9423-c82bc6c23edd";
  await page.getByRole("button", { name: "Создать сообщество" }).press("Enter");
  await expect(page.getByLabel("Название")).toHaveValue("");
  await expect(page.getByLabel("Правила сообщества")).toHaveValue("");
  await fillForm(page);
  viewer = "";
  await check();
  await expect(page.getByRole("link", { name: "войдите в аккаунт" })).toHaveAttribute("href", "/login");
  await expect(page.getByLabel("Название")).toHaveCount(0);
  viewer = id;
  await check();
  await expect(page.getByLabel("Название")).toHaveValue("");
  expect(sent).toEqual([id]);
});

test("DVP-114 прежний 201 не прерывает работу в заново открытой форме", async ({ page }) => {
  await page.route(`**/api/users/${id}/profile`, route => route.fulfill({
    json: { userId: id, username: "reader", displayName: "Читатель", bio: null },
  }));
  const wait = Promise.withResolvers<void>();
  const started = Promise.withResolvers<void>();
  const finished = Promise.withResolvers<void>();
  let count = 0;
  await page.route(api, async route => {
    count++;
    started.resolve();
    await wait.promise;
    await route.fulfill({ status: 201, json: { id } });
    finished.resolve();
  });
  await page.goto("/communities/new");
  await fillForm(page);
  await page.getByRole("button", { name: "Создать сообщество" }).press("Enter");
  await started.promise;
  await page.getByRole("link", { name: "Мой аккаунт" }).press("Enter");
  await expect(page).toHaveURL("/login");
  await page.goBack();
  const field = page.getByLabel("Название");
  await field.fill("Другая группа");
  wait.resolve();
  await finished.promise;
  await page.waitForLoadState("networkidle");
  await expect(page).toHaveURL("/communities/new");
  await expect(field).toHaveValue("Другая группа");
  await expect(field).toBeFocused();
  expect(count).toBe(1);
});

test("DVP-110 выход в соседней вкладке удаляет черновик даже при возврате автора", async ({ page, context }) => {
  let guest = false;
  await page.route("**/api/identity/session", route =>
    route.fulfill(guest ? { status: 401 } : { json: { userId: id, username: "reader" } }));
  const other = await context.newPage();
  await other.goto("/register");
  const notify = () => other.evaluate(() => {
    const channel = new BroadcastChannel("imageboard.account");
    channel.postMessage("session");
    channel.close();
  });
  await page.goto("/communities/new");
  await fillForm(page);
  guest = true;
  await notify();
  await expect(page.getByLabel("Название")).toHaveCount(0);
  await expect(page.getByRole("link", { name: "войдите в аккаунт" })).toBeVisible();
  guest = false;
  await notify();
  await expect(page.getByLabel("Название")).toHaveValue("");
  await expect(page.getByLabel("Правила сообщества")).toHaveValue("");
});

test("DVP-114 задержанное тело ответа не прерывает чтение ленты", async ({ page }) => {
  await page.route(api, route => route.fulfill({ status: 201, json: { id } }));
  await page.route("**/api/feed/fresh", route => route.fulfill({ json: { items: [], nextCursor: null } }));
  await page.goto("/communities/new");
  await fillForm(page);
  // Задерживаем чтение JSON уже после получения статуса.
  const gate = await page.evaluateHandle(() => {
    const wait = Promise.withResolvers<void>();
    const started = Promise.withResolvers<void>();
    const finished = Promise.withResolvers<void>();
    const read = Response.prototype.json;
    Response.prototype.json = async function () {
      const body = await read.call(this);
      if (this.status === 201) {
        started.resolve();
        await wait.promise;
        finished.resolve();
      }
      return body;
    };
    return { wait, started, finished };
  });
  await page.getByRole("button", { name: "Создать сообщество" }).press("Enter");
  await gate.evaluate(g => g.started.promise);
  const fresh = page.getByRole("link", { name: "Свежее" });
  await fresh.press("Enter");
  await expect(page.getByText("Здесь пока нет постов.")).toBeVisible();
  await fresh.focus();
  await gate.evaluate(g => { g.wait.resolve(); return g.finished.promise; });
  await page.waitForLoadState("networkidle");
  await expect(page).toHaveURL("/feed/fresh");
  await expect(fresh).toBeFocused();
});

for (const status of [401, 409]) {
  test(`DVP-110 после ${status} без тела нельзя показать черновик новому пользователю`, async ({ page }) => {
    let sent = 0;
    await page.route("**/api/identity/session", route =>
      route.fulfill(sent ? { status: 401 } : { json: { userId: id, username: "reader" } }));
    await page.route(api, route => {
      sent++;
      return route.fulfill({ status, body: "{" });
    });
    await page.goto("/communities/new");
    await fillForm(page);
    await page.getByRole("button", { name: "Создать сообщество" }).press("Enter");
    await expect(page.getByLabel("Название")).toHaveCount(0);
    await expect(page.getByLabel("Правила сообщества")).toHaveCount(0);
    await expect(page.getByRole("link", { name: "войдите в аккаунт" })).toBeVisible();
    expect(sent).toBe(1);
  });
}

test("DVP-114 после перепроверки того же автора успешный 201 открывает сообщество", async ({ page }) => {
  const wait = Promise.withResolvers<void>();
  let sent = 0;
  await page.route(api, async route => {
    sent++;
    await wait.promise;
    await route.fulfill({ status: 201, json: { id } });
  });
  await page.route(api + "/" + id, route => route.fulfill({ json: { id, ...fields } }));
  await page.goto("/communities/new");
  await fillForm(page);
  const post = page.waitForRequest(api);
  await page.getByRole("button", { name: "Создать сообщество" }).click();
  await post;
  const session = page.waitForResponse("**/api/identity/session");
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await session;
  await expect(page.getByLabel("Название")).toHaveValue(fields.name);
  wait.resolve();
  await expect(page).toHaveURL(path);
  expect(sent).toBe(1);
});
