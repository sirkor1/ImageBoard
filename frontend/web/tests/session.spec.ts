import { expect, test } from "@playwright/test";

const api = "**/api/identity/session";
const user = { userId: "052360a7-2e6a-4a2e-8e17-dacfbce1b594", username: "test_reader" };
const password = "Sparrows over snow 27";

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
