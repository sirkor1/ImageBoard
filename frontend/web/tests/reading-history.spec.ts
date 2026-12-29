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
  await expect(page.getByRole("main").getByRole("link", { name: "Войти", exact: true })).toBeVisible();
  expect(requests).toBe(0);
});

test("сбой записи при открытии не мешает набрать комментарий и не вызывает повтор", async ({ page }) => {
  const batches: Batch[] = [];
  await page.clock.install();
  await page.route(historyApi, route => {
    batches.push(route.request().postDataJSON());
    return route.abort();
  });
  await openPost(page);
  await expect.poll(() => batches.length).toBe(1);
  const draft = page.getByRole("textbox").first();
  await draft.fill("Мой черновик");
  await page.clock.runFor(35000);
  await expect(draft).toHaveValue("Мой черновик");
  await expect(draft).toBeFocused();
  expect(batches).toEqual([{ expectedUserId: owner.userId,
    events: [{ postId: posts[0].id, kind: "viewed", at: expect.any(String) }] }]);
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
  await expect(page.getByRole("main").getByRole("link", { name: "Войти", exact: true })).toBeVisible();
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
    await page.route("**/api/feed/" + feed + "*", route => route.fulfill({
      json: { items: posts, nextCursor: null },
      headers: { "X-Reading-User-Id": owner.userId, "X-Server-Time": new Date().toISOString() },
    }));
    try {
      await page.goto("/feed/" + feed);
      await expect(page.locator("article").first()).toBeInViewport();
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
      await expect.poll(() => events().filter(e => e.postId === posts[0].id).map(e => e.kind)).toEqual(["seen"]);
    } finally {
      pending.resolve();
    }
  });
}

test("публичная лента без владельца открывается до проверки сессии и остаётся доступной при сбое", async ({ page }) => {
  const events = await capture(page);
  const pending = Promise.withResolvers<void>();
  await page.route("**/api/identity/session", async route => {
    await pending.promise;
    await route.abort();
  });
  await page.clock.install();
  const failure = page.waitForEvent("requestfailed", request => request.url().endsWith("/api/identity/session"));
  try {
    await page.goto("/feed/fresh");
    await expect(page.locator("article").first()).toBeInViewport();
    await expect(page.getByText("Проверяем сессию…")).toHaveCount(0);
  } finally {
    pending.resolve();
  }
  await failure;
  await page.clock.runFor(1500);
  await expect(page.getByText("Не удалось проверить сессию.")).toHaveCount(0);
  await expect(page.locator("article")).toHaveCount(posts.length);
  expect(events()).toHaveLength(0);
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

for (const status of [400, 401, 409, 503]) {
  test("ответ " + status + " на фоновую отметку не перезагружает ленту и не вызывает повтор", async ({ page }) => {
    let calls = 0;
    let reads = 0;
    let sessions = 0;
    await page.clock.install();
    await page.route("**/api/feed/fresh*", route => {
      reads++;
      return route.fulfill({ json: { items: posts, nextCursor: null } });
    });
    await page.route("**/api/identity/session", route => {
      sessions++;
      return route.fulfill({ json: owner });
    });
    await page.route(historyApi, route => {
      calls++;
      return route.fulfill({ status, json: { code: "clock_skew", serverTime: new Date().toISOString() } });
    });
    await page.goto("/feed/fresh");
    const link = page.locator("article a[href^='/posts/']").first();
    await expect(link).toBeInViewport();
    await link.focus();
    const counts = { reads, sessions };
    const response = page.waitForResponse(historyApi);
    await page.clock.runFor(1600);
    await response;
    await page.clock.runFor(35000);
    await expect(link).toBeFocused();
    expect({ reads, sessions }).toEqual(counts);
    expect(calls).toBe(1);
  });
}

test("зависшая отметка не задерживает переход и отправку следующей отметки", async ({ page }) => {
  const pending = Promise.withResolvers<void>();
  const batches: Batch[] = [];
  await page.route(historyApi, async route => {
    batches.push(route.request().postDataJSON());
    if (batches.length === 1) await pending.promise;
    await route.fulfill({ status: 204 });
  });
  await page.route("**/api/feed/hot*", route => route.fulfill({ json: { items: [posts[12]], nextCursor: null } }));
  try {
    await page.goto("/feed/fresh");
    await expect.poll(() => batches.length).toBe(1);
    await page.locator('a[href="/feed/hot"]').first().click();
    await expect(page.locator("article")).toHaveCount(1);
    await expect.poll(() => batches.some(b => b.events.some(e => e.postId === posts[12].id))).toBe(true);
  } finally {
    pending.resolve();
  }
});

test("после навигации и восстановления сети потерянные отметки не отправляются снова", async ({ page }) => {
  await page.clock.install();
  let requests = 0;
  let online = false;
  await page.route(historyApi, route => {
    requests++;
    return online ? route.fulfill({ status: 204 }) : route.abort();
  });
  await page.route("**/api/feed/hot*", route => route.fulfill({ json: { items: [], nextCursor: null } }));
  await page.goto("/feed/fresh");
  await expect(page.locator("article").first()).toBeInViewport();
  await page.clock.runFor(1500);
  await expect.poll(() => requests).toBe(1);
  await page.locator('a[href="/feed/hot"]').first().click();
  await expect(page.getByText("Новых публикаций нет")).toBeVisible();
  online = true;
  await page.clock.runFor(35000);
  expect(requests).toBe(1);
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

test("выход после потери связи не переносит просмотр в следующую сессию", async ({ page }) => {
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

test("два запроса на вкладку, лишние пакеты пропадают и ошибка освобождает место", async ({ page }) => {
  await page.clock.install();
  // Навигация на медленном исполнителе не должна исчерпать 5 секунд до отмены запроса.
  await page.clock.pauseAt(await page.evaluate(() => Date.now() + 1000));
  const blocked = [Promise.withResolvers<void>(), Promise.withResolvers<void>()];
  const sent: string[] = [];
  await page.route(historyApi, async route => {
    const index = sent.length;
    sent.push(route.request().postDataJSON().events[0].postId);
    if (blocked[index]) await blocked[index].promise;
    if (index === 0) await route.abort();
    else await route.fulfill({ status: 204 });
  });
  let index = 0;
  await page.route("**/api/feed/*", route => route.fulfill({
    json: { items: [posts[index]], nextCursor: null }, headers: { "X-Reading-User-Id": owner.userId },
  }));
  async function visit(i: number) {
    index = i;
    const url = i % 2 ? "/feed/hot" : "/feed/fresh";
    if (!i) await page.goto(url);
    else await page.locator('a[href="' + url + '"]').first().click();
    await expect(page.locator("article")).toHaveAttribute("data-reading-id", posts[i].id);
    await expect(page.locator("article")).toBeInViewport();
    await page.clock.runFor(1300);
  }
  try {
    await visit(0);
    await expect.poll(() => sent.length).toBe(1);
    await visit(1);
    await expect.poll(() => sent.length).toBe(2);
    await visit(2);
    const failed = page.waitForEvent("requestfailed", request => request.url().endsWith("/api/reading-history"));
    blocked[0].resolve();
    await failed;
    await visit(3);
    await expect.poll(() => sent.length).toBeGreaterThanOrEqual(3);
    blocked[1].resolve();
    await page.clock.runFor(15000);
    expect(sent).toEqual([posts[0].id, posts[1].id, posts[3].id]);
  } finally {
    blocked.forEach(item => item.resolve());
  }
});

test("догрузка наблюдает только новые карточки и обходится без GET сессии", async ({ page }) => {
  await page.route("**/api/me/ignored-tags", route => route.fulfill({ json: [] }));
  await page.addInitScript(() => {
    const observe = IntersectionObserver.prototype.observe;
    IntersectionObserver.prototype.observe = function (node) {
      if (node instanceof HTMLElement && node.dataset.readingId)
        node.dataset.observed = String(Number(node.dataset.observed ?? 0) + 1);
      observe.call(this, node);
    };
  });
  let sessions = 0;
  await page.route("**/api/identity/session", route => {
    sessions++;
    return route.fulfill({ json: owner });
  });
  await capture(page);
  await page.route("**/api/feed/fresh*", route => {
    const more = route.request().url().includes("cursor=");
    return route.fulfill({
      headers: { "X-Reading-User-Id": owner.userId },
      json: {
        items: more ? posts.slice(10).map(item => ({ ...item, tags: ["тема"] })) : posts.slice(0, 10),
        nextCursor: more ? null : "more",
      },
    });
  });
  await page.goto("/feed/fresh");
  const cards = page.locator("article");
  await expect(cards.first()).toHaveAttribute("data-observed", /\d+/);
  const first = await cards.first().elementHandle();
  const initial = await cards.first().getAttribute("data-observed");
  await page.getByRole("button", { name: "Показать ещё" }).click();
  await expect(cards).toHaveCount(14);
  await expect(cards.last()).toHaveAttribute("data-observed", /\d+/);
  expect(await first.evaluate(el => el.isConnected)).toBe(true);
  expect(await cards.first().getAttribute("data-observed")).toBe(initial);
  expect(sessions).toBe(0);
});

test("пустая порция с продолжением не завершает поиск и не создаёт бесконечный цикл", async ({ page }) => {
  const cursors: string[] = [];
  await capture(page);
  await page.route("**/api/feed/fresh*", route => {
    const cursor = new URL(route.request().url()).searchParams.get("cursor");
    if (cursor) cursors.push(cursor);
    const nextCursor = cursor === "p2" ? "p3" : cursor === "p1" ? "p2" : "p1";
    return route.fulfill({
      headers: { "X-Reading-User-Id": owner.userId },
      json: cursor === "p3" ? { items: [posts[0]], nextCursor: null } : { items: [], nextCursor },
    });
  });
  await page.goto("/feed/fresh");
  const more = page.getByRole("button", { name: "Показать ещё" });
  await expect(more).toBeVisible();
  expect(cursors).toEqual(["p1", "p2"]);
  await expect(page.getByText("Новых публикаций нет")).toHaveCount(0);
  await more.press("Enter");
  await expect(page.getByRole("link", { name: posts[0].preview })).toBeFocused();
  await expect(page.getByText("Конец ленты")).toBeVisible();
  expect(cursors).toEqual(["p1", "p2", "p3"]);
  await page.reload();
  await expect(page.getByRole("link", { name: posts[0].preview })).toBeVisible();
  expect(cursors).toEqual(["p1", "p2", "p3", "p1", "p2", "p3"]);
});

test("сообщество продолжает пустую порцию по защищённому курсору", async ({ page }) => {
  const community = { id: "44bd7c17-028e-430f-ad03-3741750bafbf", name: "Чтение" };
  const path = "/communities/" + community.id;
  await page.route("**/api" + path, route => route.fulfill({ json: { ...community, rules: "Правила" } }));
  await page.route("**/api" + path + "/membership", route => route.fulfill({ status: 401 }));
  await capture(page);
  await page.route("**/api/posts/community/*", route => {
    const query = new URL(route.request().url()).search;
    if (query && query !== "?cursor=protected") return route.fulfill({ status: 400 });
    return route.fulfill({
      headers: { "X-Reading-User-Id": owner.userId },
      json: query ? { items: [{ ...posts[0], community }], hasMore: false }
        : { items: [], hasMore: true, nextCursor: "protected" },
    });
  });
  await page.goto(path);
  await expect(page.getByRole("link", { name: posts[0].preview })).toBeVisible();
  await expect(page.getByText("Конец ленты")).toBeVisible();
});
