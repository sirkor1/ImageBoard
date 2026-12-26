import { expect, test } from "@playwright/test";

const userId = "052360a7-2e6a-4a2e-8e17-dacfbce1b594";
const profilePath = `/users/${userId}`;
const profileApi = `**/api/users/${userId}/profile`;
const sessionApi = "**/api/identity/session";
const user = { userId, username: "test_reader" };
const profile = { ...user, displayName: "Читатель", bio: "Заметки о книгах" };

test.beforeEach(async ({ page }) => {
  await page.route(`**/api/posts/personal/${userId}`, route => route.fulfill({ json: [] }));
});

test("владелец открывает профиль по ссылке и сохраняет изменения", async ({ page }) => {
  let saved = profile;
  await page.route(sessionApi, (route) => route.fulfill({ json: user }));
  await page.route(profileApi, async (route) => {
    if (route.request().method() === "PUT") {
      const update = route.request().postDataJSON();
      expect(update).toEqual({ displayName: "Автор", bio: "Новое описание" });
      saved = { ...profile, ...update };
    }
    await route.fulfill({ json: saved });
  });

  await page.goto("/login");
  await page.getByRole("link", { name: profile.displayName }).click();
  await expect(page).toHaveURL(profilePath);
  const form = page.getByRole("form", { name: "Редактирование профиля" });
  await expect(form.getByLabel("Отображаемое имя")).toHaveValue(profile.displayName);
  await form.getByLabel("Отображаемое имя").fill("Автор");
  await form.getByLabel("О себе").fill("Новое описание");
  await form.getByRole("button", { name: "Сохранить профиль" }).click();
  await expect(form.getByRole("status")).toHaveText("Профиль сохранён.");
  await page.reload();
  await expect(page.getByRole("heading", { name: "Автор" })).toBeVisible();
  await expect(page.getByRole("paragraph").filter({ hasText: "Новое описание" })).toBeVisible();
  await page.goto("/login");
  await expect(page.getByRole("link", { name: "Автор" })).toHaveAttribute("href", profilePath);
});

for (const authenticated of [false, true]) {
  test(authenticated ? "другой пользователь видит публичный профиль" : "гость видит публичный профиль", async ({ page }) => {
    await page.route(sessionApi, (route) => authenticated
      ? route.fulfill({ json: { userId: "762a74be-68ab-4ce8-9423-c82bc6c23edd", username: "visitor" } })
      : route.fulfill({ status: 401 }));
    await page.route(profileApi, (route) => route.fulfill({ json: profile }));

    const session = page.waitForResponse((response) => response.url().endsWith("/api/identity/session"));
    await page.goto(profilePath);
    await session;
    await expect(page.getByRole("heading", { name: profile.displayName })).toBeVisible();
    await expect(page.getByText(profile.bio)).toBeVisible();
    await expect(page.getByRole("button", { name: "Сохранить профиль" })).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Написать пост в профиле" })).toHaveCount(0);
  });
}

test("ошибка списка не скрывает профиль, гость может повторить чтение личных постов", async ({ page }) => {
  const postId = "17f0ac13-e458-44bc-9702-0ae200011630";
  await page.route(sessionApi, route => route.fulfill({ status: 401 }));
  await page.route(profileApi, route => route.fulfill({ json: profile }));
  let failed = true;
  await page.route(`**/api/posts/personal/${userId}`, route => failed
    ? route.fulfill({ status: 500 })
    : route.fulfill({ json: [{ id: postId, preview: "Моя заметка", publishedAt: "2026-12-26T08:00:00Z" }] }));
  await page.goto(profilePath);
  await expect(page.getByText("Не удалось загрузить посты.")).toBeVisible();
  await expect(page.getByText(profile.bio)).toBeVisible();
  failed = false;
  await page.getByRole("button", { name: "Обновить посты" }).click();
  await expect(page.getByRole("link", { name: "Моя заметка" })).toHaveAttribute("href", `/posts/${postId}`);
});

test("неизвестный пользователь отображается как отсутствующий", async ({ page }) => {
  await page.route(sessionApi, (route) => route.fulfill({ status: 401 }));
  await page.route(profileApi, (route) => route.fulfill({ status: 404 }));

  await page.goto(profilePath);
  await expect(page.getByText("Пользователь не найден.")).toBeVisible();
});

test("отказ в сохранении сохраняет публичные данные на странице и правки в форме", async ({ page }) => {
  await page.route(sessionApi, (route) => route.fulfill({ json: user }));
  await page.route(profileApi, (route) => route.request().method() === "PUT"
    ? route.fulfill({ status: 403 })
    : route.fulfill({ json: profile }));

  await page.goto(profilePath);
  await page.getByLabel("Отображаемое имя").fill("Автор");
  await page.getByRole("button", { name: "Сохранить профиль" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toHaveText("Редактировать профиль может только владелец.");
  await expect(page.getByRole("heading", { name: profile.displayName })).toBeVisible();
  await expect(page.getByLabel("Отображаемое имя")).toHaveValue("Автор");
});
