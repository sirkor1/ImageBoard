import { expect, test } from "@playwright/test";
import { mockReaderAccess } from "./mock-moderation";

test.beforeEach(mockReaderAccess);

const id = "44bd7c17-028e-430f-ad03-3741750bafbf";
const path = `/communities/${id}`;
const membership = `**/api${path}/membership`;
const community = { id, name: "Книжный клуб", rules: "Обсуждайте книги." };
const none = { role: "none", canPublish: false };
const member = { role: "member", canPublish: true };
const owner = { role: "owner", canPublish: true };

test.beforeEach(async ({ page, context }) => {
  await context.route("**/api/posts/community/*", route => route.fulfill({ json: { items: [], hasMore: false } }));
  await page.route(`**/api${path}`, (route) => route.fulfill({ json: community }));
});

test("вступление и выход обновляют права по ответу API и сохраняются после перезагрузки", async ({ page, context, baseURL }) => {
  await context.addCookies([{ name: "ImageBoard.Session", value: "test", url: baseURL! }]);
  const writes: string[] = [];
  const pending = Promise.withResolvers<void>();
  let state = none;
  await page.route(membership, async (route) => {
    const request = route.request();
    expect(await request.headerValue("cookie")).toContain("ImageBoard.Session=test");
    if (request.method() === "GET") return route.fulfill({ json: state });
    expect(request.postData()).toBeNull();
    writes.push(request.method());
    await pending.promise;
    state = request.method() === "PUT" ? member : none;
    await route.fulfill({ status: 204 });
  });
  await page.goto(path);
  const join = page.getByRole("button", { name: "Вступить в сообщество" });
  const leave = page.getByRole("button", { name: "Выйти из сообщества" });
  await expect(page.getByText("Публикация недоступна.")).toBeVisible();
  await join.dblclick();
  await expect(page.getByRole("button", { name: "Вступаем…" })).toBeDisabled();
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(page.getByRole("button", { name: "Вступаем…" })).toBeDisabled();
  pending.resolve();
  await expect(page.getByText("Вы участник сообщества")).toBeVisible();
  await expect(page.getByText("Можно публиковать посты.")).toBeVisible();
  await page.reload();
  await expect(leave).toBeVisible();
  await leave.press("Enter");
  await expect(join).toBeVisible();
  await page.reload();
  await expect(page.getByText("Публикация недоступна.")).toBeVisible();
  expect(writes).toEqual(["PUT", "DELETE"]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("быстрый ответ между кликами не отменяет вступление и выход", async ({ page }) => {
  const writes: string[] = [];
  let state = none;
  await page.route(membership, (route) => {
    const method = route.request().method();
    if (method === "GET") return route.fulfill({ json: state });
    writes.push(method);
    state = method === "PUT" ? member : none;
    return route.fulfill({ status: 204 });
  });
  await page.clock.install();
  await page.goto(path);
  const join = page.getByRole("button", { name: "Вступить в сообщество" });
  const leave = page.getByRole("button", { name: "Выйти из сообщества" });
  await expect(join).toBeEnabled();
  await page.clock.pauseAt(await page.evaluate(() => Date.now() + 1000));

  for (const [action, opposite] of [[join, leave], [leave, join]]) {
    await action.click();
    await expect(opposite).toBeVisible();
    await page.clock.fastForward(200);
    await expect(opposite).toBeDisabled();
    // Второе нажатие попадает уже на кнопку противоположного действия.
    await page.mouse.down({ clickCount: 2 });
    await page.mouse.up({ clickCount: 2 });
    await page.clock.fastForward(500);
    await expect(opposite).toBeEnabled();
    await expect(page).toHaveURL(path);
  }
  expect(writes).toEqual(["PUT", "DELETE"]);
  await expect(page.getByText("Публикация недоступна.")).toBeVisible();
});

test("при возврате во вкладку обновляются членство и состояние сессии", async ({ page }) => {
  let state: typeof member | null = member;
  const pending = Promise.withResolvers<void>();
  const started = Promise.withResolvers<void>();
  let delayRead = false;
  await page.route(membership, async (route) => {
    expect(route.request().method()).toBe("GET");
    const response = state ? { json: state } : { status: 401 };
    if (delayRead) {
      started.resolve();
      await pending.promise;
    }
    await route.fulfill(response);
  });
  await page.goto(path);
  await expect(page.getByText("Можно публиковать посты.")).toBeVisible();

  state = none;
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(page.getByText("Публикация недоступна.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Вступить в сообщество" })).toBeVisible();

  // Запрос старой сессии ещё не завершён, когда пользователь возвращается после выхода.
  delayRead = true;
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await started.promise;
  try {
    delayRead = false;
    state = null;
    await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await expect(page.getByRole("link", { name: "Войдите" })).toHaveAttribute("href", "/login");
  } finally {
    pending.resolve();
  }
  await expect(page.getByRole("main").getByRole("button")).toHaveCount(0);
  await expect(page.getByText(community.rules)).toBeVisible();
});

test("две открытые вкладки видят вступление, выход и завершение сессии", async ({ page, context }) => {
  const other = await context.newPage();
  await other.route(`**/api${path}`, (route) => route.fulfill({ json: community }));
  let state: typeof member | null = none;
  const user = { userId: "052360a7-2e6a-4a2e-8e17-dacfbce1b594", username: "test_reader" };
  await context.route("**/api/posts/community/*", route => route.fulfill({
    headers: { "X-Reading-User-Id": state ? user.userId : "guest" }, json: { items: [], hasMore: false },
  }));
  await context.route(membership, (route) => {
    const method = route.request().method();
    if (method === "GET") return route.fulfill(state ? { json: state } : { status: 401 });
    state = method === "PUT" ? member : none;
    return route.fulfill({ status: 204 });
  });
  await page.goto(path);
  await expect(page.getByText("Публикация недоступна.")).toBeVisible();
  await other.goto(path);
  await other.getByRole("button", { name: "Вступить в сообщество" }).click();
  await expect(page.getByText("Можно публиковать посты.")).toBeVisible();
  await other.getByRole("button", { name: "Выйти из сообщества" }).click();
  await expect(page.getByText("Публикация недоступна.")).toBeVisible();

  await other.route(`**/api/users/${user.userId}/profile`, (route) => route.fulfill({ status: 404 }));
  await other.route("**/api/identity/session", (route) => {
    if (route.request().method() === "GET") return route.fulfill({ json: user });
    expect(route.request().method()).toBe("DELETE");
    state = null;
    return route.fulfill({ status: 204 });
  });
  await other.getByRole("link", { name: "Мой аккаунт" }).click();
  await other.getByRole("button", { name: "Выйти", exact: true }).click();
  await expect(page.getByRole("link", { name: "Войдите" })).toBeVisible();
  await expect(page.getByRole("banner").getByRole("link", { name: "Войти" })).toHaveAttribute("href", "/login");
  await expect(page.getByRole("main").getByRole("button")).toHaveCount(0);
});

test("после отказа в выходе владелец видит причину и сохраняет право публикации", async ({ page }) => {
  let state = member;
  await page.route(membership, (route) => {
    if (route.request().method() === "GET") return route.fulfill({ json: state });
    expect(route.request().method()).toBe("DELETE");
    state = owner;
    return route.fulfill({ status: 409 });
  });
  await page.goto(path);
  await page.getByRole("button", { name: "Выйти из сообщества" }).click();
  await expect(page.getByText("Вы владелец сообщества")).toBeVisible();
  await expect(page.getByText("Можно публиковать посты. Владелец не может выйти из сообщества.")).toBeVisible();
  await expect(page.getByRole("main").getByRole("button")).toHaveCount(0);
});

for (const action of ["вступление", "возврат фокуса"]) {
  test(`при истечении сессии шапка и участие предлагают войти, правила остаются доступны — ${action}`, async ({ page }) => {
    let signedIn = true;
    await page.route("**/api/posts/community/*", route => route.fulfill({
      headers: { "X-Reading-User-Id": signedIn ? "052360a7-2e6a-4a2e-8e17-dacfbce1b594" : "guest" },
      json: { items: [], hasMore: false },
    }));
    await page.route(membership, route => route.fulfill(signedIn ? { json: none } : { status: 401 }));
    await page.goto(path);
    const account = page.getByRole("banner").locator('a[href="/login"]');
    await expect(account).toHaveText("Мой аккаунт");
    const join = page.getByRole("button", { name: "Вступить в сообщество" });
    await expect(join).toBeVisible();
    signedIn = false;
    if (action === "вступление") await join.click();
    else await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    const login = page.getByRole("link", { name: "Войдите" });
    await expect(login).toHaveAttribute("href", "/login");
    await expect(account).toHaveText("Войти");
    await page.reload();
    await expect(login).toBeVisible();
    await expect(page.getByText(community.rules)).toBeVisible();
    await expect(page.getByRole("main").getByRole("button")).toHaveCount(0);
  });
}

test("после ошибки повторяется только чтение, правила остаются доступны", async ({ page }) => {
  let writes = 0;
  let state: object = { role: "member" };
  await page.route(membership, (route) => {
    if (route.request().method() === "GET") return route.fulfill({ json: state });
    writes++;
    state = member;
    return route.abort();
  });
  await page.goto(path);
  const retry = page.getByRole("button", { name: "Проверить участие" });
  await expect(page.getByText("Не удалось проверить участие.")).toBeVisible();
  await expect(page.getByText(community.rules)).toBeVisible();
  state = none;
  await retry.click();
  await page.getByRole("button", { name: "Вступить в сообщество" }).click();
  await expect(page.getByText("Не удалось подтвердить изменение.")).toBeVisible();
  await retry.click();
  await expect(page.getByText("Вы участник сообщества")).toBeVisible();
  expect(writes).toBe(1);
});

test("исчезнувшее сообщество нельзя принять за доступное для вступления", async ({ page }) => {
  await page.route(membership, (route) => route.fulfill({ status: 404 }));
  await page.goto(path);
  await expect(page.getByText("Сообщество больше недоступно.")).toBeVisible();
  await expect(page.getByRole("main").getByRole("button")).toHaveCount(0);
});

test("DVP-119 участие загружается до получения правил, действия ждут подтверждения", async ({ page }) => {
  const hold = Promise.withResolvers<void>();
  await page.route(`**/api${path}`, async route => {
    await hold.promise;
    await route.fulfill({ json: community });
  });
  await page.route(membership, route => route.fulfill({ json: owner }));
  const early = page.waitForResponse(membership, { timeout: 5000 });
  await page.goto(path);
  await early;
  await expect(page.getByRole("link", { name: "Написать пост" })).toHaveCount(0);
  hold.resolve();
  await expect(page.getByText(community.rules)).toBeVisible();
  await expect(page.getByRole("link", { name: "Написать пост" })).toBeVisible();
});

test("DVP-119 правила доступны во время ожидания и повтора участия", async ({ page, context }) => {
  const hold = Promise.withResolvers<void>();
  let rules = 0;
  let reads = 0;
  let retry = false;
  await context.addCookies([{ url: "http://127.0.0.1:3100", name: "probe", value: "test" }]);
  await page.route(`**/api${path}`, async route => {
    rules++;
    expect(await route.request().headerValue("cookie")).toBeNull();
    await route.fulfill({ json: community });
  });
  await page.route(membership, async route => {
    reads++;
    await hold.promise;
    await route.fulfill(retry ? { json: owner } : { status: 500 });
  });
  await page.goto(path);
  await expect(page.getByText(community.rules)).toBeVisible();
  hold.resolve();
  await expect(page.getByText("Не удалось проверить участие.")).toBeVisible();
  retry = true;
  const before = [rules, reads];
  await page.getByRole("button", { name: "Проверить участие" }).press("Enter");
  await expect(page.getByRole("link", { name: "Написать пост" })).toBeVisible();
  expect([rules, reads]).toEqual([before[0], before[1] + 1]);
});
