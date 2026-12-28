import { expect, test, type Page } from "@playwright/test";
import { mockRatings } from "./mock-ratings";

const owner = { userId: "00000000-0000-4000-8000-000000000001", username: "Reader" };
const posts = Array.from({ length: 14 }, (_, i) => ({
  id: "00000000-0000-4000-8000-" + (i + 11).toString().padStart(12, "0"),
  preview: "Публикация " + (i + 1), publishedAt: "2026-01-02T10:00:00Z",
  author: { userId: owner.userId, displayName: "Автор" }, community: null, tags: [],
}));
const historyApi = "**/api/reading-history*";
type ReadingEvent = { postId: string; kind: string; at: string };
type Batch = { expectedUserId: string; events: ReadingEvent[] };

test.beforeEach(async ({ page }) => {
  await mockRatings({ context: page.context() });
  await page.route("**/api/identity/session", route => route.fulfill({ json: owner }));
  await page.route("**/api/feed/fresh*", route => route.fulfill({ json: { items: posts, nextCursor: null } }));
});

async function capture(page: Page) {
  const batches: Batch[] = [];
  await page.route(historyApi, route => {
    batches.push(route.request().postDataJSON());
    return route.fulfill({ status: 204 });
  });
  return () => batches.flatMap(batch => batch.events);
}

test("пролистывание видимой карточки оставляет её на месте и не отмечает пропущенные", async ({ page }) => {
  const events = await capture(page);
  await page.goto("/feed/fresh");
  const cards = page.locator("article");
  await expect(cards.first()).toBeInViewport();
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  expect(events()).toHaveLength(0);
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await expect.poll(() => events().filter(e => e.postId === posts[0].id).map(e => e.kind)).toEqual(["seen"]);
  await expect(cards).toHaveCount(posts.length);
  await expect.poll(() => events().some(e => e.kind === "viewed")).toBeTruthy();
  expect(events().some(e => e.postId === posts[7].id)).toBeFalsy();
});

test("длинная карточка требует непрерывной секунды в видимой вкладке", async ({ page }) => {
  const events = await capture(page);
  await page.clock.install();
  await page.goto("/feed/fresh");
  await page.addStyleTag({ content: "article { min-height: 250vh }" });
  await expect(page.locator("article").first()).toBeInViewport();
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "hidden" });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await page.clock.fastForward(2500);
  expect(events()).toHaveLength(0);
  await page.evaluate(() => {
    Reflect.deleteProperty(document, "visibilityState");
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect(page.locator("article").first()).toBeInViewport();
  await page.clock.runFor(600);
  expect(events()).toHaveLength(0);
  await page.clock.runFor(800);
  await expect.poll(() => events().map(e => e.kind)).toEqual(["viewed"]);
});

test("видимость меньше половины не даёт просмотр, при 50% отсчёт начинается заново", async ({ page }) => {
  const events = await capture(page);
  await page.clock.install();
  await page.goto("/feed/fresh");
  const card = page.locator("article").first();
  await expect(card).toBeInViewport();
  await card.evaluate(element => {
    element.style.height = "300px";
    const bottom = element.getBoundingClientRect().bottom + scrollY;
    element.style.position = "relative";
    element.style.top = (Math.round(bottom) - bottom) + "px";
    window.scrollTo(0, Math.round(bottom) - 149);
  });
  await page.clock.runFor(1300);
  expect(events().filter(e => e.postId === posts[0].id)).toHaveLength(0);
  expect(await card.evaluate(element => element.getBoundingClientRect().bottom)).toBe(149);
  await page.evaluate(() => window.scrollBy(0, -1));
  expect(await card.evaluate(element => element.getBoundingClientRect().bottom)).toBe(150);
  await page.clock.runFor(750);
  expect(events().filter(e => e.postId === posts[0].id)).toHaveLength(0);
  await page.clock.runFor(600);
  await expect.poll(() => events().filter(e => e.postId === posts[0].id).map(e => e.kind)).toEqual(["viewed"]);
});

test("гость не отправляет отметки и не запрашивает личную историю", async ({ page }) => {
  await page.route("**/api/identity/session", route => route.fulfill({ status: 401 }));
  let requests = 0;
  await page.route(historyApi, route => {
    requests++;
    return route.fulfill({ status: 401 });
  });
  await page.clock.install();
  await page.goto("/feed/fresh");
  await expect(page.locator("article").first()).toBeInViewport();
  await page.clock.runFor(1500);
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await page.clock.runFor(1500);
  await page.goto("/history");
  await expect(page.getByRole("link", { name: "Войти", exact: true })).toBeVisible();
  expect(requests).toBe(0);
});

test("открытие и повтор после потери связи сохраняют время и владельца", async ({ page }) => {
  const batches: Batch[] = [];
  await page.route(historyApi, route => {
    batches.push(route.request().postDataJSON());
    return batches.length === 1 ? route.abort() : route.fulfill({ status: 204 });
  });
  await openPost(page);
  await expect.poll(() => batches.length).toBe(2);
  expect(batches[1]).toEqual(batches[0]);
  expect(batches[0]).toMatchObject({ expectedUserId: owner.userId, events: [{ postId: posts[0].id, kind: "viewed" }] });
});

test("конец ленты ведёт в личную историю, догрузка с клавиатуры и смена сессии", async ({ page }) => {
  await page.route("**/api/feed/hot*", route => route.fulfill({ json: { items: [], nextCursor: null } }));
  await page.route(historyApi, route => {
    expect(route.request().method()).toBe("GET");
    expect(route.request().headers()["x-expected-user-id"]).toBe(owner.userId);
    return route.fulfill({ json: route.request().url().includes("?cursor=next")
      ? { items: [posts[1]], nextCursor: null } : { items: [posts[0]], nextCursor: "next" } });
  });
  await page.goto("/feed/hot");
  await expect(page.getByText("Новых публикаций нет")).toBeVisible();
  await page.getByRole("link", { name: "Просмотренное" }).click();
  await expect(page.getByRole("heading", { name: "Просмотренное" })).toBeVisible();
  await page.getByRole("button", { name: "Показать ещё" }).press("Enter");
  await expect(page.getByRole("link", { name: posts[1].preview })).toBeFocused();
  await page.route("**/api/identity/session", route => route.fulfill({ status: 401 }));
  await page.evaluate(() => new BroadcastChannel("imageboard.account").postMessage("session"));
  await expect(page.getByRole("link", { name: "Войти", exact: true })).toBeVisible();
  await expect(page.locator("article")).toHaveCount(0);
});

async function openPost(page: Page) {
  await page.route("**/api/posts/" + posts[0].id, route =>
    route.fulfill({ json: { ...posts[0], text: posts[0].preview } }));
  await page.route("**/api/posts/*/comments/page*", route => route.fulfill({ json: { items: [], nextCursor: null } }));
  await page.goto("/posts/" + posts[0].id);
}

test("смена аккаунта в другом окне не открывает старый пост за нового читателя", async ({ page, context }) => {
  const batches: Batch[] = [];
  await page.route(historyApi, route => {
    batches.push(route.request().postDataJSON());
    return route.fulfill({ status: 204 });
  });
  await openPost(page);
  await expect.poll(() => batches.length).toBe(1);
  const other = await context.newPage();
  await other.route("**/api/identity/session", route => route.fulfill({ status: 401 }));
  await other.goto("/login");
  const second = { ...owner, userId: posts[2].id };
  await page.route("**/api/identity/session", route => route.fulfill({ json: second }));
  const refreshed = page.waitForResponse("**/api/identity/session");
  await other.evaluate(() => new BroadcastChannel("imageboard.account").postMessage("session"));
  await refreshed;
  await expect(page.getByRole("textbox").first()).toBeVisible();
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  await page.reload();
  await expect.poll(() => batches.length).toBeGreaterThan(1);
  await expect(page.getByRole("textbox").first()).toBeVisible();
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  expect(batches.map(batch => batch.expectedUserId)).toEqual([owner.userId, second.userId]);
});

for (const feed of ["fresh", "hot"]) {
  test("задержка сессии не теряет пролистывание в " + feed, async ({ page }) => {
    const events = await capture(page);
    const pending = Promise.withResolvers<void>();
    await page.route("**/api/identity/session", async route => {
      await pending.promise;
      await route.fulfill({ json: owner });
    });
    const path = "**/api/feed/" + feed + "*";
    await page.route(path, route => route.fulfill({ json: { items: posts, nextCursor: null } }));
    const loaded = page.waitForResponse(path);
    await page.goto("/feed/" + feed);
    await loaded;
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const card = page.locator("article").first();
    try {
      await expect(page.getByText("Проверяем сессию…").first()).toBeVisible({ timeout: 2000 });
      await expect(card).toHaveCount(0);
    } finally {
      pending.resolve();
    }
    await expect(card).toBeInViewport();
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    await expect.poll(() => events().filter(e => e.postId === posts[0].id).map(e => e.kind)).toEqual(["seen"]);
  });
}

test("ответ ленты позволяет пролистнуть карточку до ответа о сессии", async ({ page }) => {
  const events = await capture(page);
  const pending = Promise.withResolvers<void>();
  await page.route("**/api/identity/session", async route => {
    await pending.promise;
    await route.fulfill({ json: owner });
  });
  await page.route("**/api/feed/fresh*", route => route.fulfill({
    json: { items: posts, nextCursor: null },
    headers: { "X-Reading-User-Id": owner.userId, "X-Server-Time": new Date().toISOString() },
  }));
  try {
    await page.goto("/feed/fresh");
    await expect(page.locator("article").first()).toBeInViewport();
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    await expect.poll(() => events().filter(e => e.postId === posts[0].id).map(e => e.kind)).toEqual(["seen"]);
  } finally {
    pending.resolve();
  }
});

test("после ошибки сессии можно повторить проверку и получить просмотр", async ({ page }) => {
  const events = await capture(page);
  await page.route("**/api/identity/session", route => route.abort());
  await page.goto("/feed/fresh");
  await expect(page.getByText("Не удалось проверить сессию.").first()).toBeVisible();
  await page.route("**/api/identity/session", route => route.fulfill({ json: owner }));
  await page.getByRole("button", { name: "Повторить проверку" }).click();
  await expect.poll(() => events().some(e => e.kind === "viewed")).toBeTruthy();
});

for (const offset of [-120000, 120000]) {
  test("время просмотра по серверу при сдвиге часов " + offset, async ({ page }) => {
    const events = await capture(page);
    const now = Date.now();
    await page.clock.setFixedTime(new Date(now + offset));
    await page.route("**/api/identity/session", route => route.fulfill({
      json: owner, headers: { "X-Server-Time": new Date(now).toISOString() },
    }));
    await openPost(page);
    await expect.poll(() => events().length).toBe(1);
    expect(Math.abs(Date.parse(events()[0].at) - now)).toBeLessThan(15000);
  });
}

test("только явная ошибка часов даёт одну коррекцию всего пакета", async ({ page }) => {
  const batches: Batch[] = [];
  const serverTime = new Date(Date.now() - 120000).toISOString();
  await page.clock.install();
  await page.route(historyApi, route => {
    batches.push(route.request().postDataJSON());
    return route.fulfill({ status: 400, json: { code: "clock_skew", serverTime } });
  });
  await page.goto("/feed/fresh");
  await expect(page.locator("article").first()).toBeInViewport();
  await page.clock.runFor(1500);
  await expect.poll(() => batches.length).toBe(2);
  expect(batches[0].events.length).toBeGreaterThan(1);
  expect(batches[1].events.map(e => e.postId)).toEqual(batches[0].events.map(e => e.postId));
  for (const event of batches[1].events)
    expect(Math.abs(Date.parse(event.at) - Date.parse(serverTime))).toBeLessThan(5000);
  await page.clock.runFor(35000);
  expect(batches).toHaveLength(2);
});

test("обычная ошибка валидации не запускает повтор", async ({ page }) => {
  let calls = 0;
  await page.clock.install();
  await page.route(historyApi, route => {
    calls++;
    return route.fulfill({ status: 400, json: {} });
  });
  await openPost(page);
  await expect.poll(() => calls).toBe(1);
  await page.clock.runFor(35000);
  expect(calls).toBe(1);
});

test("вкладка повторяет исходный пакет после перехода и 10 секунд без связи", async ({ page }) => {
  await page.clock.install();
  const batches: Batch[] = [];
  let online = false;
  await page.route(historyApi, route => {
    batches.push(route.request().postDataJSON());
    return online ? route.fulfill({ status: 204 }) : route.abort();
  });
  await page.route("**/api/feed/hot*", route => route.fulfill({ json: { items: [], nextCursor: null } }));
  await page.goto("/feed/fresh");
  await expect(page.locator("article").first()).toBeInViewport();
  await page.clock.runFor(1500);
  await expect.poll(() => batches.length).toBeGreaterThan(0);
  await page.locator('a[href="/feed/hot"]').first().click();
  await expect(page.getByText("Новых публикаций нет")).toBeVisible();
  for (const delay of [1000, 2000, 4000, 3000]) {
    await page.clock.runFor(delay);
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(resolve)));
  }
  const offline = batches.length;
  online = true;
  await page.clock.runFor(31000);
  await expect.poll(() => batches.length).toBe(offline + 1);
  expect(batches.at(-1)).toEqual(batches[0]);
});

test("при смене владельца между порциями лента не смешивает карточки", async ({ page }) => {
  let reader = owner.userId;
  await page.route("**/api/feed/fresh*", route => {
    const more = new URL(route.request().url()).searchParams.has("cursor");
    return route.fulfill({
      json: { items: [posts[more ? 1 : 0]], nextCursor: more ? null : "more" },
      headers: { "X-Reading-User-Id": reader },
    });
  });
  const events = await capture(page);
  await page.goto("/feed/fresh");
  await expect(page.locator("article")).toHaveCount(1);
  reader = "guest";
  await page.getByRole("button", { name: "Показать ещё" }).click();
  await expect(page.getByText("Сессия изменилась.")).toBeVisible();
  await expect(page.locator("article")).toHaveCount(0);
  await page.getByRole("button", { name: "Проверить аккаунт" }).click();
  await expect(page.locator("article")).toHaveCount(1);
  expect(events().some(event => event.postId === posts[1].id)).toBeFalsy();
});

test("при выходе во время сбоя старая очередь прекращает повторы", async ({ page }) => {
  await page.clock.install();
  let requests = 0;
  await page.route(historyApi, route => {
    requests++;
    return route.abort();
  });
  await openPost(page);
  await expect.poll(() => requests).toBe(1);
  await page.route("**/api/identity/session", route => route.fulfill({ status: 401 }));
  const checked = page.waitForResponse("**/api/identity/session");
  await page.evaluate(() => new BroadcastChannel("imageboard.account").postMessage("session"));
  await checked;
  const before = requests;
  await page.clock.runFor(35000);
  expect(requests).toBe(before);
});
