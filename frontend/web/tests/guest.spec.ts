import { expect, test, type Page } from "@playwright/test";
import { mockRatings } from "./mock-ratings";

const id = (n: number) => `84000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const author = { userId: id(1), displayName: "Лена" };
const community = { id: id(2), name: "Прогулки", rules: "Берегите природу" };
const post = { id: id(3), author, community, publishedAt: "2026-12-27T09:10:11.123456Z",
  preview: "Утро у реки", text: "Утро у реки. Маршрут вдоль берега." };
const personal = { ...post, id: id(4), community: null, preview: "Личная заметка", text: "Личная заметка о парке." };
const comment = { id: id(5), author, text: "А где мост?", createdAt: post.publishedAt, parentId: null,
  status: "Active", canReply: true, hasReplies: false, depth: 0 };
const list = `/api/posts/community/${community.id}`;
const path = `/communities/${community.id}`;

test.beforeEach(mockRatings);
test.beforeEach(async ({ page }) => {
  await page.route("**/api/identity/session", route => route.fulfill({ status: 401 }));
  await page.route("**/api/communities/*/membership", route => route.fulfill({ status: 401 }));
  await page.route("**/api" + path, route => route.fulfill({ json: community }));
  await page.route("**/api/feed/*", route => route.fulfill({ json: { items: [post, personal], nextCursor: null } }));
  for (const item of [post, personal]) {
    await page.route("**/api/posts/" + item.id, route => route.fulfill({ json: item }));
  }
  await page.route("**/api/posts/*/comments/page**", route => route.fulfill({ json: { items: [comment], nextCursor: null } }));
});

function observeWrites(page: Page) {
  const writes: string[] = [];
  page.on("request", request => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith("/api/") && request.method() !== "GET" && !path.endsWith("/summary")) writes.push(path);
  });
  return writes;
}

test("главная открывает Горячее, из обеих лент можно читать посты без входа", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL("/");
  await expect(page.getByRole("heading", { name: "Горячее" })).toBeVisible();
  await expect(page.getByRole("article")).toHaveCount(2);
  await page.getByRole("link", { name: "Свежее" }).press("Enter");
  await expect(page).toHaveURL("/feed/fresh");
  await page.getByRole("link", { name: /Личная заметка/ }).click();
  await expect(page.getByText(personal.text)).toBeVisible();
  await expect(page.getByRole("banner").getByRole("link", { name: "Войти" })).toHaveAttribute("href", "/login");
  await page.goBack();
  await page.getByRole("link", { name: "Горячее" }).press("Enter");
  await expect(page).toHaveURL("/feed/hot");
  await page.getByRole("link", { name: /Утро у реки/ }).press("Enter");
  await expect(page.getByText(post.text)).toBeVisible();
  await page.getByRole("banner").getByRole("link", { name: "Горячее" }).press("Enter");
  await expect(page).toHaveURL("/feed/hot");
});

test("после обновления вкладки Escape возвращает фокус на прежнюю стрелку того же поста", async ({ page }) => {
  await page.goto("/");
  const trigger = page.getByRole("article").filter({ hasText: personal.preview }).getByRole("button", { name: "Против" });
  await trigger.press("Enter");
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.route("**/api/feed/hot", route => route.fulfill({ json: { items: [personal], nextCursor: null } }));
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await expect(page.locator("article .rating")).toHaveText(["Рейтинг 0"]);
  await page.keyboard.press("Escape");
  await expect(trigger).toBeFocused();
});

test("сообщество загружает посты с точной границей и восстанавливает фокус после чтения", async ({ page }) => {
  const next = { ...post, id: id(6), preview: "Вечер", text: "Вечер в парке." };
  await page.route("**/api/posts/" + next.id, route => route.fulfill({ json: next }));
  await page.route("**" + list + "**", route => {
    const query = new URL(route.request().url()).searchParams;
    if (!query.size) return route.fulfill({ json: { items: [post], hasMore: true } });
    expect(Object.fromEntries(query)).toEqual({ beforePublishedAt: post.publishedAt, beforeId: post.id });
    return route.fulfill({ json: { items: [next], hasMore: false } });
  });
  await page.goto(path);
  await expect(page.getByRole("link", { name: author.displayName })).toBeVisible();
  await page.getByRole("button", { name: "Показать ещё" }).press("Enter");
  const link = page.getByRole("link", { name: /Вечер/ });
  await expect(link).toBeFocused();
  await link.press("Enter");
  await expect(page.getByText(next.text)).toBeVisible();
  await page.goBack();
  await expect(link).toBeFocused();
  await expect(page.getByRole("listitem")).toHaveCount(2);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test("посты из другого источника не показаны, повтор открывает пустой список", async ({ page }) => {
  let failed = true;
  await page.route("**" + list, route => route.fulfill({ json: { items: failed ? [personal] : [], hasMore: false } }));
  await page.goto(path);
  await expect(page.getByText(community.rules)).toBeVisible();
  await expect(page.getByText("Не удалось загрузить ленту.")).toBeVisible();
  await expect(page.getByText(personal.preview)).toHaveCount(0);
  failed = false;
  await page.getByRole("button", { name: "Попробовать ещё раз" }).press("Enter");
  await expect(page.getByText("Здесь пока нет постов.")).toBeVisible();
});

test("гость выбирает вход или регистрацию для ответа, комментария и обоих направлений голоса", async ({ page }) => {
  const writes = observeWrites(page);
  await page.goto("/posts/" + post.id);
  const dialog = page.getByRole("dialog");
  for (const target of ["Оценка поста", "Оценка комментария"]) {
    const group = page.getByRole("group", { name: target });
    for (const name of ["За", "Против"]) {
      const trigger = group.getByRole("button", { name, exact: true });
      await trigger.press("Enter");
      await expect(dialog.getByRole("link", { name: "Войти" })).toBeFocused();
      await expect(dialog.getByRole("link", { name: "Зарегистрироваться" })).toHaveAttribute("href", "/register");
      await page.keyboard.press("Escape");
      await expect(trigger).toBeFocused();
      await expect(group).toHaveText("Рейтинг 0");
    }
  }
  await page.getByRole("button", { name: "Ответить", exact: true }).press("Enter");
  await dialog.getByRole("link", { name: "Зарегистрироваться" }).press("Enter");
  await expect(page).toHaveURL("/register");
  await expect(page.getByLabel("Имя пользователя")).toBeVisible();
  await page.goBack();
  const comments = page.getByRole("region", { name: "Комментарии", exact: true });
  await expect(comments.getByRole("textbox")).toHaveCount(0);
  await expect(comments.getByRole("link", { name: "Зарегистрироваться" })).toBeVisible();
  await comments.getByRole("link", { name: "Войти" }).press("Enter");
  await expect(page).toHaveURL("/login");
  await expect(page.getByLabel("Имя пользователя")).toBeVisible();
  expect(writes).toEqual([]);
});

for (const from of ["/feed/hot", path]) {
  test("создание поста предлагает две формы без отправки из " + from, async ({ page }) => {
    const writes = observeWrites(page);
    await page.route("**" + list, route => route.fulfill({ json: { items: [], hasMore: false } }));
    await page.goto(from);
    await page.getByRole("link", { name: "Написать пост" }).press("Enter");
    await expect(page).toHaveURL("/posts/new" + (from === path ? "?communityId=" + community.id : ""));
    await expect(page.getByRole("main").getByRole("link", { name: "Войти", exact: true })).toHaveAttribute("href", "/login");
    await expect(page.getByRole("link", { name: "Зарегистрироваться" })).toHaveAttribute("href", "/register");
    await expect(page.getByRole("textbox")).toHaveCount(0);
    expect(writes).toEqual([]);
  });
}
