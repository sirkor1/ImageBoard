import { expect, test, type Page } from "@playwright/test";

const api = "**/api/identity/accounts";
const password = "Sparrows over snow 27";

async function fillForm(page: Page) {
  await page.goto("/register");
  await page.getByLabel("Имя пользователя").fill("test_reader");
  await page.getByLabel("Пароль", { exact: true }).fill(password);
}

test("форма отправляет учётные данные и показывает подтверждение", async ({ page }) => {
  await page.route(api, async (route) => {
    expect(route.request().method()).toBe("POST");
    expect(route.request().postDataJSON()).toEqual({ username: "test_reader", password });
    await route.fulfill({ status: 201, json: { userId: "052360a7-2e6a-4a2e-8e17-dacfbce1b594" } });
  });

  await fillForm(page);
  await page.getByRole("button", { name: "Зарегистрироваться" }).click();
  await expect(page.getByRole("status")).toContainText("Учётная запись создана");
  await expect(page.getByRole("status")).toContainText("test_reader");
  await expect(page.getByLabel("Пароль", { exact: true })).toHaveCount(0);
});

test("занятое имя отмечено в форме, доступна повторная отправка", async ({ page }) => {
  await page.route(api, async (route) => {
    if (route.request().postDataJSON().username === "test_reader") {
      await route.fulfill({ status: 409, json: { title: "Это имя пользователя уже занято." } });
      return;
    }

    await route.fulfill({ status: 201, json: { userId: "052360a7-2e6a-4a2e-8e17-dacfbce1b594" } });
  });

  await fillForm(page);
  const username = page.getByLabel("Имя пользователя");
  const button = page.getByRole("button", { name: "Зарегистрироваться" });
  await button.click();
  await expect(page.getByRole("main").getByRole("alert")).toHaveText("Выберите другое имя пользователя.");
  await expect(username).toHaveAttribute("aria-invalid", "true");
  await expect(username).toHaveAccessibleDescription(/Это имя пользователя уже занято/);
  await username.fill("another_reader");
  await button.click();
  await expect(page.getByRole("status")).toContainText("another_reader");
});

test("ошибка валидации API привязана к полю пароля", async ({ page }) => {
  const message = "Введите от 15 до 128 символов, включая хотя бы один непробельный.";
  await page.route(api, (route) => route.fulfill({ status: 400, json: { errors: { password: [message] } } }));

  await fillForm(page);
  const input = page.getByLabel("Пароль", { exact: true });
  await input.fill("short");
  await page.getByRole("button", { name: "Зарегистрироваться" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toHaveText("Проверьте данные регистрации.");
  await expect(input).toHaveAccessibleDescription(/Введите от 15 до 128 символов/);
});

test("длинное имя, менеджер паролей и блокировка повторной отправки", async ({ page }) => {
  const confirm = Promise.withResolvers<void>();
  let count = 0;
  await page.route(api, async route => {
    count++;
    await confirm.promise;
    await route.fulfill({ status: 201, json: {} });
  });
  await fillForm(page);
  await page.getByLabel("Имя пользователя").fill("W".repeat(32));
  await expect(page.getByLabel("Пароль", { exact: true })).toHaveAttribute("autocomplete", "new-password");
  await page.getByRole("button", { name: "Зарегистрироваться" }).dblclick();
  await expect(page.getByRole("button", { name: "Регистрация…" })).toHaveAttribute("aria-busy", "true");
  confirm.resolve();
  await expect(page.getByRole("status")).toContainText("W".repeat(32));
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  expect(count).toBe(1);
});
