import { expect, test } from "@playwright/test";
import { mockRatings } from "./mock-ratings";

const me = { userId: "052360a7-2e6a-4a2e-8e17-dacfbce1b594", username: "reader" };
const ignored = "**/api/me/ignored-tags";

test.beforeEach(mockRatings);

test("изменение в карточке обновляет ленту, выход возвращает гостевую выдачу", async ({ page }) => {
  let hidden = false;
  let guest = false;
  const post = { id: "17f0ac13-e458-44bc-9702-0ae200011630", publishedAt: "2026-12-26T07:35:00Z",
    author: { ...me, displayName: "Автор" }, preview: "Развязка", community: null, tags: ["кино", "спойлеры"] };
  await page.route("**/api/identity/session", route => route.fulfill(guest ? { status: 401 } : { json: me }));
  await page.route("**/api/feed/fresh", route => route.fulfill({ json: { items: hidden && !guest ? [] : [post], nextCursor: null } }));
  await page.route(ignored, route => route.fulfill({ json: hidden ? ["спойлеры"] : [] }));
  await page.route(ignored + "/*", route => {
    hidden = true;
    return route.fulfill({ status: 204 });
  });
  await page.goto("/feed/fresh");
  const button = page.getByRole("button", { name: "Игнорировать в лентах #спойлеры" });
  await expect(button).toBeVisible();
  await button.press("Enter");
  await expect(page.getByText("Здесь пока нет постов.")).toBeVisible();
  guest = true;
  await page.evaluate(() => new BroadcastChannel("imageboard.account").postMessage("session"));
  await expect(page.getByText("Развязка")).toBeVisible();
  await expect(button).not.toBeVisible();
});

test("игнор с клавиатуры сохраняется при переходе и при отказе удаления", async ({ page }) => {
  let signedIn = true;
  let tags: string[] = [];
  let denied = true;
  await page.route("**/api/identity/session", route =>
    route.fulfill(signedIn ? { json: me } : { status: 401 }));
  await page.route(ignored, route => route.fulfill({ json: tags }));
  await page.route(ignored + "/*", route => {
    const key = decodeURIComponent(new URL(route.request().url()).pathname.split("/").at(-1)!);
    if (route.request().method() === "PUT") tags = [key];
    else if (denied) return route.fulfill({ status: 500 });
    else tags = [];
    return route.fulfill({ status: 204 });
  });
  await page.route("**/api/posts/by-tag?*", route => route.fulfill({ json: { items: [], nextCursor: null } }));
  await page.goto("/settings/ignored-tags");
  const input = page.getByLabel("Добавить тег");
  await expect(input).toBeVisible();
  await input.fill("#Научная Фантастика");
  await input.press("Enter");
  await page.getByRole("link", { name: "#научная-фантастика" }).press("Enter");
  await expect(page.getByText("Постов с этим тегом пока нет")).toBeVisible();
  const remove = page.getByRole("button", { name: /Перестать игнорировать/ });
  await remove.press("Enter");
  await expect(page.getByRole("main").getByRole("alert")).toContainText("не сохранено");
  await expect(remove).toBeEnabled();
  denied = false;
  await remove.click();
  await expect(page.getByRole("button", { name: /Игнорировать в лентах/ })).toBeVisible();
  await page.goBack();
  await expect(page.getByText("Список пуст.")).toBeVisible();
  signedIn = false;
  await page.evaluate(() => new BroadcastChannel("imageboard.account").postMessage("session"));
  await expect(input).not.toBeVisible();
  await expect(page.getByRole("link", { name: "Войти", exact: true })).toBeVisible();
});
