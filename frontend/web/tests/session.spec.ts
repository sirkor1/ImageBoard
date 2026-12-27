import { expect, test } from "@playwright/test";
import { mockReaderAccess } from "./mock-moderation";

test.beforeEach(mockReaderAccess);

const api = "**/api/identity/session";
const user = { userId: "052360a7-2e6a-4a2e-8e17-dacfbce1b594", username: "test_reader" };
const password = "Sparrows over snow 27";
const second = { userId: "a7a5a52f-f063-43d9-a56a-6c2dff7e7c2d", username: "second_reader" };

test("две вкладки аккаунта видят выход и новый вход без цепочки уведомлений", async ({ context, page }) => {
  const other = await context.newPage();
  let current: typeof user | null = user;
  const calls: string[] = [];
  await context.route("**/api/users/*/profile", route => route.fulfill({ status: 404 }));
  await context.route(api, route => {
    const method = route.request().method();
    calls.push(method);
    if (method === "DELETE") {
      current = null;
      return route.fulfill({ status: 204 });
    }
    if (method === "POST") current = second;
    return route.fulfill(current ? { json: current } : { status: 401 });
  });
  for (const tab of [page, other]) {
    await tab.goto("/login");
    await expect(tab.getByRole("link", { name: user.username })).toBeVisible();
  }
  calls.length = 0;
  await other.getByRole("button", { name: "Выйти" }).press("Enter");
  await expect(page.getByLabel("Имя пользователя")).toBeVisible();
  expect(calls).toEqual(["GET", "DELETE", "GET"]);
  calls.length = 0;
  await other.getByLabel("Имя пользователя").fill(second.username);
  await other.getByLabel("Пароль", { exact: true }).fill(password);
  await other.getByRole("button", { name: "Войти", exact: true }).press("Enter");
  for (const tab of [page, other]) {
    await expect(tab.getByRole("link", { name: second.username })).toHaveAttribute("href", "/users/" + second.userId);
  }
  expect(calls).toEqual(["POST", "GET"]);
});

test("выход при пропущенном сигнале не завершает сессию другого пользователя", async ({ page }) => {
  let current = user;
  let deletes = 0;
  await page.route("**/api/users/*/profile", route => route.fulfill({ status: 404 }));
  await page.route(api, route => {
    if (route.request().method() === "DELETE") {
      deletes++;
      return route.fulfill({ status: 204 });
    }
    return route.fulfill({ json: current });
  });
  await page.goto("/login");
  await expect(page.getByRole("link", { name: user.username })).toBeVisible();
  current = second;
  await page.getByRole("button", { name: "Выйти" }).press("Space");
  await expect(page.getByRole("link", { name: second.username }).or(page.getByLabel("Имя пользователя"))).toBeVisible();
  expect(deletes).toBe(0);
  await expect(page.getByRole("link", { name: second.username })).toBeVisible();
});

test("возврат закрывает выход, запоздалые сессия и профиль не заменяют новый аккаунт", async ({ page }) => {
  const wait = Promise.withResolvers<void>();
  const previous = Promise.withResolvers<void>();
  let mode: "initial" | "stale" | "new" = "initial";
  await page.route(api, async route => {
    expect(route.request().method()).toBe("GET");
    if (mode === "new") return route.fulfill({ json: second });
    if (mode === "stale") {
      previous.resolve();
      await wait.promise;
    }
    await route.fulfill({ json: user });
  });
  await page.route("**/api/users/*/profile", async route => {
    if (route.request().url().includes(second.userId)) return route.fulfill({ json: { ...second, displayName: "Второй" } });
    await wait.promise;
    await route.fulfill({ json: { ...user, displayName: "Первый" } });
  });
  const profile = page.waitForRequest("**/api/users/*/profile");
  await page.goto("/login");
  await profile;
  await expect(page.getByRole("link", { name: user.username })).toBeVisible();
  mode = "stale";
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await expect(page.getByRole("button", { name: "Выйти" })).toHaveCount(0);
  await previous.promise;
  mode = "new";
  await page.evaluate(() => {
    const channel = new BroadcastChannel("imageboard.account");
    channel.postMessage("session");
    channel.close();
  });
  await expect(page.getByRole("link", { name: "Второй" })).toBeVisible();
  wait.resolve();
  await expect(page.getByRole("link", { name: "Второй" })).toHaveAttribute("href", "/users/" + second.userId);
  await expect(page.getByRole("main")).not.toContainText("Первый");
});

test("после восстановления страницы неверный 200 и обрыв скрывают старый аккаунт до повтора", async ({ page }) => {
  let mode: "ok" | "invalid" | "offline" | "guest" = "ok";
  await page.route("**/api/users/*/profile", route => route.fulfill({ status: 404 }));
  await page.route(api, route => {
    if (mode === "invalid") return route.fulfill({ json: { ...user, username: " " } });
    if (mode === "offline") return route.abort();
    if (mode === "guest") return route.fulfill({ status: 401 });
    return route.fulfill({ json: user });
  });
  await page.goto("/login");
  const main = page.getByRole("main");
  await expect(main).toContainText(user.username);
  mode = "invalid";
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
  const retry = main.getByRole("button", { name: "Попробовать ещё раз" });
  await expect(retry).toBeVisible();
  await expect(main).not.toContainText(user.username);
  mode = "offline";
  const failure = page.waitForEvent("requestfailed", request => request.url().endsWith("/api/identity/session"));
  await retry.press("Enter");
  await failure;
  await expect(main.getByRole("alert")).toContainText("Не удалось проверить сессию");
  mode = "guest";
  await retry.press("Enter");
  await expect(main.getByLabel("Имя пользователя")).toBeVisible();
});

test("возврат к форме того же гостя сохраняет введённые данные", async ({ page }) => {
  await page.route(api, route => route.fulfill({ status: 401 }));
  await page.goto("/login");
  await page.getByLabel("Имя пользователя").fill(user.username);
  await page.getByLabel("Пароль", { exact: true }).fill(password);
  const checked = page.waitForResponse(api);
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await checked;
  await expect(page.getByRole("button", { name: "Войти", exact: true })).toBeEnabled();
  await expect(page.getByLabel("Имя пользователя")).toHaveValue(user.username);
  await expect(page.getByLabel("Пароль", { exact: true })).toHaveValue(password);
});

test("вход, обновление страницы и выход", async ({ page }) => {
  await page.route(`**/api/users/${user.userId}/profile`, (route) =>
    route.fulfill({ json: { ...user, displayName: user.username, bio: null } }));
  await page.route(api, async (route) => {
    const request = route.request();
    if (request.method() === "POST") {
      expect(request.postDataJSON().username).toBe(user.username);
      if (request.postDataJSON().password !== password) {
        await route.fulfill({ status: 401 });
        return;
      }
      await route.fulfill({ status: 200, json: user, headers: {
        "Set-Cookie": "ImageBoard.Session=browser-test; Path=/; HttpOnly; SameSite=Strict",
      } });
      return;
    }

    const cookie = await request.headerValue("cookie");
    if (!cookie?.includes("ImageBoard.Session=browser-test")) {
      await route.fulfill({ status: 401 });
      return;
    }
    if (request.method() === "DELETE") {
      await route.fulfill({ status: 204, headers: {
        "Set-Cookie": "ImageBoard.Session=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict",
      } });
      return;
    }
    expect(request.method()).toBe("GET");
    await route.fulfill({ status: 200, json: user });
  });

  await page.goto("/register");
  await page.getByRole("link", { name: "Войти" }).click();
  const login = page.getByRole("region", { name: "Вход" });
  await login.getByLabel("Имя пользователя").fill(user.username);
  await login.getByLabel("Пароль", { exact: true }).fill("An incorrect password 27");
  await login.getByRole("button", { name: "Войти", exact: true }).click();
  await expect(page.getByRole("main").getByRole("alert")).toHaveText("Неверное имя пользователя или пароль.");
  await page.getByLabel("Пароль", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Войти", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Вы вошли" })).toBeVisible();

  await page.reload();
  await expect(page.getByRole("heading", { name: "Вы вошли" })).toBeVisible();
  await expect(page.getByRole("main")).toContainText(user.username);
  await page.getByRole("button", { name: "Выйти" }).click();
  await expect(page.getByRole("heading", { name: "Вход" })).toBeVisible();

  await page.reload();
  await expect(page.getByRole("button", { name: "Войти", exact: true })).toBeVisible();
});

test("форма сообщает об ограничении попыток входа", async ({ page }) => {
  await page.route(api, (route) => route.request().method() === "POST"
    ? route.fulfill({ status: 429, headers: { "Retry-After": "30" } })
    : route.fulfill({ status: 401 }));

  await page.goto("/login");
  const login = page.getByRole("region", { name: "Вход" });
  await login.getByLabel("Имя пользователя").fill(user.username);
  await login.getByLabel("Пароль", { exact: true }).fill(password);
  await login.getByRole("button", { name: "Войти", exact: true }).click();
  await expect(login.getByRole("alert")).toHaveText("Слишком много попыток входа. Попробуйте чуть позже.");
  await expect(login.getByRole("button", { name: "Войти", exact: true })).toBeEnabled();
});

test("сбой выхода сохраняет аккаунт, повтор с 401 возвращает форму", async ({ page }) => {
  const wait = Promise.withResolvers<void>();
  let deletes = 0;
  await page.route("**/api/users/*/profile", route => route.fulfill({ json: { ...user, displayName: "Автор" } }));
  await page.route(api, async route => {
    if (route.request().method() !== "DELETE") return route.fulfill({ json: user });
    deletes++;
    await wait.promise;
    await route.fulfill({ status: deletes === 1 ? 500 : 401 });
  });
  await page.goto("/login");
  const exit = page.getByRole("button", { name: "Выйти" });
  await exit.press("Enter");
  await expect(page.getByRole("button", { name: "Выходим…" })).toBeDisabled();
  wait.resolve();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("Не удалось выйти");
  await expect(page.getByRole("link", { name: "Автор" })).toBeVisible();
  await exit.press("Space");
  await expect(page.getByLabel("Имя пользователя")).toBeVisible();
  expect(deletes).toBe(2);
});

test("ошибка проверки сессии допускает повтор, пустая форма не отправляется", async ({ page }) => {
  const wait = Promise.withResolvers<void>();
  const calls: string[] = [];
  let retry = false;
  await page.route(api, async route => {
    calls.push(route.request().method());
    await wait.promise;
    await route.fulfill({ status: retry ? 401 : 500 });
  });
  await page.goto("/login");
  const main = page.getByRole("main");
  await expect(main.getByRole("status")).toHaveText("Проверяем сессию…");
  wait.resolve();
  await expect(main.getByRole("alert")).toContainText("Не удалось проверить сессию");
  // В dev React может отменить первый запрос при повторной установке эффекта.
  expect(calls.length).toBeGreaterThan(0);
  expect(calls.every(method => method === "GET")).toBe(true);
  calls.length = 0;
  retry = true;
  await main.getByRole("button", { name: "Попробовать ещё раз" }).press("Enter");
  await main.getByRole("button", { name: "Войти", exact: true }).press("Enter");
  await expect(main.getByLabel("Имя пользователя")).toBeFocused();
  expect(calls).toEqual(["GET"]);
});
