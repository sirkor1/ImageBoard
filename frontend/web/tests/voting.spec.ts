import { expect, test, type Page } from "@playwright/test";

const uuid = (n: number) => "10000000-0000-4000-8000-" + String(n).padStart(12, "0");
const author = { userId: uuid(1), displayName: "Автор", username: "reader" };
const post = { id: uuid(2), publishedAt: "2026-06-14T06:42:00Z", author, community: null, text: "Маршрут", preview: "Маршрут" };
const comments = [3, 4, 5].map(n => ({
  id: uuid(n), author, text: "Реплика " + n, depth: 0, parentId: null, createdAt: post.publishedAt,
  canReply: true, hasReplies: false, status: n === 5 ? "DeletedByAuthor" : "Active",
}));
const path = "/posts/" + post.id;
const summary = "**/api/votes/*/summary";
const put = "**/api/votes/post/" + post.id;

async function content(page: Page) {
  await page.route("**/api/identity/session", route => route.fulfill({ json: author }));
  await page.route("**/api" + path, route => route.fulfill({ json: post }));
  await page.route("**/api" + path + "/comments/page*", route =>
    route.fulfill({ json: { items: comments, nextCursor: null } }));
}

test("свой голос сразу меняет рейтинг, после 202 нет перечитывания, отказ откатывает", async ({ page }) => {
  await content(page);
  const batches: string[][] = [];
  const values: number[] = [];
  const pending = Promise.withResolvers<void>();
  let score = 7;
  await page.route(summary, route => {
    const ids: string[] = route.request().postDataJSON().ids;
    batches.push(ids);
    return route.fulfill({ json: { viewerId: author.userId, items: ids.map(id => ({ id, score, choice: -1 })) } });
  });
  await page.route(put, async route => {
    expect(route.request().method()).toBe("PUT");
    expect(route.request().headers()["x-expected-user-id"]).toBe(author.userId);
    values.push(route.request().postDataJSON().value);
    await pending.promise;
    await route.fulfill({ status: values.length === 3 ? 503 : 202 });
  });
  await page.goto(path);
  const group = page.getByRole("group", { name: "Оценка поста" });
  const plus = group.getByRole("button", { name: "За" });
  const minus = group.getByRole("button", { name: "Против" });
  await expect(minus).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("group", { name: "Оценка комментария" })).toHaveCount(2);
  expect(batches).toEqual(expect.arrayContaining([[post.id], [uuid(3), uuid(4)]]));
  await plus.press("Enter");
  await expect(group).toContainText("9");
  await expect(plus).toHaveAttribute("aria-pressed", "true");
  await expect(plus).toBeDisabled();
  pending.resolve();
  await expect(plus).toBeEnabled();
  await expect(plus).toBeFocused();
  await plus.press("Space");
  await expect(plus).toBeEnabled();
  await expect(group).toContainText("8");
  await minus.press("Enter");
  await expect(page.getByText("Голос не принят. Попробуйте ещё раз.")).toBeVisible();
  await expect(minus).toHaveAttribute("aria-pressed", "false");
  await expect(group).toContainText("8");
  expect(values).toEqual([1, 0, -1]);
  expect(batches).toHaveLength(2);
  score = 15;
  await page.reload();
  await expect(group).toContainText("15");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test("комментарий получает независимый голос, выход в другой вкладке сбрасывает выбор", async ({ page, context }) => {
  const other = await context.newPage();
  await other.goto("/register");
  await content(page);
  let signedIn = true;
  await page.route(summary, route => {
    const ids: string[] = route.request().postDataJSON().ids;
    return route.fulfill({ json: { viewerId: signedIn ? author.userId : null,
      items: ids.map(id => ({ id, score: 2, choice: 0 })) } });
  });
  const delayed = Promise.withResolvers<void>();
  await page.route("**/api/votes/comment/" + uuid(3), async route => {
    expect(route.request().postDataJSON()).toEqual({ value: -1 });
    await delayed.promise;
    await route.fulfill({ status: 202 });
  });
  await page.goto(path);
  const groups = page.getByRole("group", { name: "Оценка комментария" });
  await groups.first().getByRole("button", { name: "Против" }).click();
  await expect(groups.first()).toContainText("1");
  await expect(groups.last()).toContainText("2");
  signedIn = false;
  await other.evaluate(() => {
    const channel = new BroadcastChannel("imageboard.account");
    channel.postMessage("session");
    channel.close();
  });
  await expect(page.getByText("Рейтинг 2", { exact: true })).toHaveCount(3);
  delayed.resolve();
  await expect(page.getByRole("button", { name: "Против" })).toHaveCount(0);
});

for (const status of [401, 409]) {
  test("смена сессии без уведомления сбрасывает пост и обсуждение — " + status, async ({ page }) => {
    await content(page);
    let expired = false;
    await page.route(summary, route => {
      const ids: string[] = route.request().postDataJSON().ids;
      const viewerId = expired ? status === 401 ? null : uuid(8) : author.userId;
      return route.fulfill({ json: { viewerId, items: ids.map(id => ({ id, score: 2, choice: expired ? 0 : 1 })) } });
    });
    const delayed = Promise.withResolvers<void>();
    await page.route("**/api/votes/comment/" + uuid(3), async route => {
      await delayed.promise;
      await route.fulfill({ status: 202 });
    });
    await page.route(put, route => {
      expired = true;
      return route.fulfill({ status });
    });
    await page.goto(path);
    const comments = page.getByRole("group", { name: "Оценка комментария" });
    await comments.first().getByRole("button", { name: "Против" }).click();
    await expect(comments.first()).toHaveText("0");
    await page.getByRole("group", { name: "Оценка поста" }).getByRole("button", { name: "За" }).click();
    if (status === 401) await expect(page.getByText("Рейтинг 2").first()).toBeVisible();
    else await expect(page.getByRole("group", { name: "Оценка поста" })).toHaveText("2");
    delayed.resolve();
    if (status === 401) await expect(page.getByText("Рейтинг 2")).toHaveCount(3);
    else {
      await expect(comments).toHaveText(["2", "2"]);
      await expect(page.locator(".rating [aria-pressed=true]")).toHaveCount(0);
    }
  });
}

test("ошибка маршрута при записи не скрывает уже прочитанный рейтинг", async ({ page }) => {
  await content(page);
  await page.route(summary, route => {
    const ids: string[] = route.request().postDataJSON().ids;
    return route.fulfill({ json: { viewerId: author.userId, items: ids.map(id => ({ id, score: 4, choice: 0 })) } });
  });
  await page.route(put, route => route.fulfill({ status: 404 }));
  await page.goto(path);
  const group = page.getByRole("group", { name: "Оценка поста" });
  await group.getByRole("button", { name: "За" }).click();
  await expect(page.getByText("Голос не принят. Попробуйте ещё раз.")).toBeVisible();
  await expect(group).toHaveText("4");
});

for (const feed of [true, false]) {
  test("возврат во вкладку сохраняет локальный голос после 202 — " + (feed ? "лента" : "профиль"), async ({ page }) => {
    await page.route("**/api/identity/session", route => route.fulfill({ json: author }));
    await page.route("**/api/users/*/profile", route => route.fulfill({ json: { ...author, bio: null } }));
    const list = feed ? "**/api/feed/fresh" : "**/api/posts/author/*";
    const continued = Promise.withResolvers<void>();
    let returning = false;
    await page.route(list, async route => {
      if (returning) await continued.promise;
      await route.fulfill({ json: { items: [post], nextCursor: null, hasMore: false } });
    });
    let reads = 0;
    await page.route(summary, route => {
      reads++;
      return route.fulfill({ json: { viewerId: author.userId, items: [{ id: post.id, score: 2, choice: 0 }] } });
    });
    await page.route(put, route => route.fulfill({ status: 202 }));
    await page.goto(feed ? "/feed/fresh" : "/users/" + author.userId);
    const group = page.getByRole("group", { name: "Оценка поста" });
    const plus = group.getByRole("button", { name: "За" });
    await plus.click();
    await expect(plus).toBeEnabled();
    await expect(group).toHaveText("3");
    returning = true;
    await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await expect(group).toHaveCount(0);
    continued.resolve();
    await expect(group).toBeVisible();
    expect(reads).toBe(1);
    await expect(group).toHaveText("3");
    await expect(plus).toHaveAttribute("aria-pressed", "true");
  });

  test("гость видит рейтинги пакетом, ошибка допускает повтор — " + (feed ? "лента" : "профиль"), async ({ page }) => {
    await page.route("**/api/identity/session", route => route.fulfill({ status: 401 }));
    const items = [post, { ...post, id: uuid(6) }];
    await page.route("**/api/feed/fresh", route => route.fulfill({ json: { items, nextCursor: null } }));
    await page.route("**/api/users/*/profile", route => route.fulfill({ json: { ...author, bio: null } }));
    await page.route("**/api/posts/author/*", route => route.fulfill({ json: { items, hasMore: false } }));
    let reads = 0;
    await page.route(summary, route => {
      reads++;
      expect(route.request().postDataJSON().ids).toEqual([post.id, uuid(6)]);
      if (reads === 1) return route.fulfill({ status: 500 });
      return route.fulfill({ json: { viewerId: null, items: items.map(({ id }) => ({ id, score: 12, choice: 0 })) } });
    });
    await page.goto(feed ? "/feed/fresh" : "/users/" + author.userId);
    await page.getByRole("button", { name: "Загрузить рейтинг" }).first().press("Enter");
    await expect(page.getByText("Рейтинг 12")).toHaveCount(2);
    await expect(page.getByRole("button", { name: "За", exact: true })).toHaveCount(0);
    expect(reads).toBe(2);
  });
}
