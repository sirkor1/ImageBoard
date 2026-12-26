import { expect, test } from "@playwright/test";

const id = "44bd7c17-028e-430f-ad03-3741750bafbf";
const path = `/communities/${id}`;
const membership = `**/api${path}/membership`;
const community = { id, name: "Книжный клуб", rules: "Обсуждайте книги." };
const none = { role: "none", canPublish: false };
const member = { role: "member", canPublish: true };
const owner = { role: "owner", canPublish: true };

test.beforeEach(async ({ page }) => {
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

test("без сессии и при её истечении остаются правила и ссылка на вход", async ({ page }) => {
  let signedIn = true;
  await page.route(membership, (route) => {
    if (route.request().method() === "PUT") signedIn = false;
    return route.fulfill(signedIn ? { json: none } : { status: 401 });
  });
  await page.goto(path);
  await page.getByRole("button", { name: "Вступить в сообщество" }).click();
  const login = page.getByRole("link", { name: "Войдите" });
  await expect(login).toHaveAttribute("href", "/login");
  await page.reload();
  await expect(login).toBeVisible();
  await expect(page.getByText(community.rules)).toBeVisible();
  await expect(page.getByRole("main").getByRole("button")).toHaveCount(0);
});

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
