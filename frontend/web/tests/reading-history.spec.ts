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
    window.scrollTo(0, Math.ceil(bottom - 140));
  });
  await page.clock.runFor(1300);
  expect(events().filter(e => e.postId === posts[0].id)).toHaveLength(0);
  await page.evaluate(() => window.scrollBy(0, -20));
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
  await page.route("**/api/posts/" + posts[0].id, route =>
    route.fulfill({ json: { ...posts[0], text: posts[0].preview } }));
  await page.route("**/api/posts/*/comments/page*", route => route.fulfill({ json: { items: [], nextCursor: null } }));
  await page.goto("/posts/" + posts[0].id);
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
