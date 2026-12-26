import { expect, test } from "@playwright/test";

const postId = "17f0ac13-e458-44bc-9702-0ae200011630";
const path = `/posts/${postId}`;
const api = `**/api${path}/comments`;
const session = "**/api/identity/session";
const author = { userId: "052360a7-2e6a-4a2e-8e17-dacfbce1b594", displayName: "Читатель" };
const other = { userId: "655a458a-1016-446c-9224-70e712fa9641", displayName: "Лена" };
const root = {
  id: "cb09bf3e-5768-44aa-81e1-bc293fa27d50", text: "Есть ли перевод?", parentId: null,
  createdAt: "2026-12-26T19:20:00Z", author,
};
const reply = {
  ...root, id: "abc18aeb-3aaa-4402-9fb0-8d66bc9527e4", parentId: root.id,
  text: "<b>Нашёл издание</b>\n" + "Я".repeat(300),
};

test.beforeEach(async ({ page }) => {
  await page.route(session, route => route.fulfill({ json: author }));
  await page.route(`**/api${path}`, route => route.fulfill({
    json: { id: postId, text: "Книжные новинки", author: other, community: null, publishedAt: root.createdAt },
  }));
});

test("комментарий и ответ остаются после обновления, ссылка возвращает фокус к родителю", async ({ page }) => {
  const submitted: unknown[] = [];
  const items = [root, reply];
  const saved = Promise.withResolvers<void>();
  await page.route(api, async route => {
    if (route.request().method() === "GET") return route.fulfill({ json: items.slice(0, submitted.length) });
    submitted.push(route.request().postDataJSON());
    await saved.promise;
    await route.fulfill({ status: 201, json: { id: items[submitted.length - 1].id } });
  });
  await page.goto(path);
  await expect(page.getByText("Пока нет комментариев.")).toBeVisible();
  await page.getByLabel("Ваш комментарий").fill(root.text);
  await page.getByRole("button", { name: "Отправить комментарий" }).dblclick();
  await expect(page.getByRole("button", { name: "Отправляем…" })).toBeDisabled();
  saved.resolve();
  const first = page.getByRole("listitem").first();
  await expect(first).toBeFocused();
  await first.getByRole("button", { name: "Ответить" }).press("Enter");
  await expect(page.getByLabel("Ваш ответ")).toBeFocused();
  await page.getByLabel("Ваш ответ").fill(reply.text);
  await page.getByRole("button", { name: "Отменить ответ" }).press("Enter");
  await expect(page.getByLabel("Ваш комментарий")).toHaveValue(reply.text);
  await first.getByRole("button", { name: "Ответить" }).press("Enter");
  await page.getByRole("button", { name: "Отправить ответ" }).press("Enter");
  await expect(page.getByRole("listitem").last()).toBeFocused();
  expect(submitted).toEqual([{ text: root.text, parentId: null }, { text: reply.text, parentId: root.id }]);
  await page.reload();
  await expect(page.getByRole("region", { name: "Комментарии", exact: true })).toBeVisible();
  await expect(page.getByRole("listitem")).toHaveCount(2);
  await expect(first.getByRole("link", { name: author.displayName })).toHaveAttribute("href", `/users/${author.userId}`);
  await expect(first).toContainText(root.text);
  await expect(page.getByText(reply.text)).toBeVisible();
  await expect(page.locator("li b")).toHaveCount(0);
  await page.getByRole("link", { name: /В ответ на комментарий/ }).press("Enter");
  await expect(first).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("гость читает обсуждение после повтора, скрытый пост закрывает доступ", async ({ page }) => {
  const loading = Promise.withResolvers<void>();
  let status = 500;
  await page.route(session, route => route.fulfill({ status: 401 }));
  await page.route(api, async route => {
    await loading.promise;
    await route.fulfill({ status, json: [root] });
  });
  await page.goto(path);
  await expect(page.getByText("Загружаем комментарии…")).toBeVisible();
  loading.resolve();
  await expect(page.getByText("Не удалось загрузить комментарии.")).toBeVisible();
  status = 200;
  await page.getByRole("button", { name: "Повторить загрузку" }).click();
  await expect(page.getByText(root.text)).toBeVisible();
  await expect(page.getByRole("link", { name: "Войдите" })).toHaveAttribute("href", "/login");
  await expect(page.getByRole("textbox")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Ответить" })).toHaveCount(0);
  status = 404;
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
  await expect(page.getByText("Обсуждение недоступно.")).toBeVisible();
  await expect(page.getByText(root.text)).toHaveCount(0);
});

test("неполное обсуждение и ошибка проверки сессии не разрешают отправку", async ({ page }) => {
  let valid = false;
  await page.route(api, route => route.fulfill({ json: valid ? [root, reply] : [reply] }));
  await page.route(session, route => route.fulfill({ status: valid ? 200 : 500, json: author }));
  const sessionFailure = page.waitForResponse(response => response.url().endsWith("/api/identity/session"));
  await page.goto(path);
  await sessionFailure;
  await expect(page.getByText("Не удалось загрузить комментарии.")).toBeVisible();
  await expect(page.getByRole("textbox")).toHaveCount(0);
  valid = true;
  await page.getByRole("button", { name: "Повторить загрузку" }).click();
  await expect(page.getByText("Не удалось проверить сессию.")).toBeVisible();
  await expect(page.getByRole("listitem")).toHaveCount(2);
  await expect(page.getByRole("textbox")).toHaveCount(0);
  await page.getByRole("button", { name: "Проверить сессию" }).click();
  await expect(page.getByRole("textbox")).toBeVisible();
});

test("черновик сохраняется только в том же аккаунте, после 401 форма скрывается", async ({ page }) => {
  let user = author;
  let expired = false;
  await page.route(session, route => expired ? route.fulfill({ status: 401 }) : route.fulfill({ json: user }));
  await page.route(api, route => {
    if (route.request().method() === "GET") return route.fulfill({ json: [root] });
    expired = true;
    return route.fulfill({ status: 401 });
  });
  await page.goto(path);
  await page.getByRole("button", { name: "Ответить" }).click();
  await page.getByLabel("Ваш ответ").fill(reply.text);
  const checked = page.waitForResponse(response => response.url().endsWith("/api/identity/session"));
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await checked;
  await expect(page.getByLabel("Ваш ответ")).toHaveValue(reply.text);
  user = other;
  await page.evaluate(() => {
    const channel = new BroadcastChannel("imageboard.account");
    channel.postMessage("session");
    channel.close();
  });
  await expect(page.getByLabel("Ваш комментарий")).toHaveValue("");
  await page.getByLabel("Ваш комментарий").fill("Ещё один");
  await page.getByRole("button", { name: "Отправить комментарий" }).click();
  await expect(page.getByRole("link", { name: "Войдите" })).toBeVisible();
  await expect(page.getByRole("textbox")).toHaveCount(0);
});

test("ошибки записи сохраняют ответ, неполное тело 201 вызывает только повтор чтения", async ({ page }) => {
  let writes = 0;
  await page.route(api, route => {
    if (route.request().method() === "GET") return route.fulfill({ json: writes === 3 ? [root, reply] : [root] });
    return route.fulfill({ status: [500, 404, 201][writes++], body: "{" });
  });
  await page.goto(path);
  await page.getByRole("button", { name: "Ответить" }).click();
  const submit = page.getByRole("button", { name: "Отправить ответ" });
  await page.getByLabel("Ваш ответ").fill(" \u200B");
  await submit.click();
  await expect(page.getByText("Проверьте текст комментария.")).toBeVisible();
  expect(writes).toBe(0);
  await page.getByLabel("Ваш ответ").fill(reply.text);
  await submit.click();
  await expect(page.getByText(/Не удалось подтвердить отправку/)).toBeVisible();
  await submit.click();
  await expect(page.getByText(/исходный комментарий больше недоступен/)).toBeVisible();
  await expect(page.getByLabel("Ваш ответ")).toHaveValue(reply.text);
  await submit.click();
  await expect(page.getByText(reply.text)).toBeVisible();
  await expect(page.getByLabel("Ваш комментарий")).toHaveValue("");
  expect(writes).toBe(3);
});
