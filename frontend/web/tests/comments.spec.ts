import { expect, test, type Route } from "@playwright/test";
import { mockRatings } from "./mock-ratings";
import { mockReaderAccess } from "./mock-moderation";

test.beforeEach(mockRatings);
test.beforeEach(mockReaderAccess);

const postId = "17f0ac13-e458-44bc-9702-0ae200011630";
const path = `/posts/${postId}`;
const collection = `/api${path}/comments`;
const api = `**${collection}**`;
const session = "**/api/identity/session";
const author = { userId: "052360a7-2e6a-4a2e-8e17-dacfbce1b594", displayName: "Читатель" };
const other = { userId: "655a458a-1016-446c-9224-70e712fa9641", displayName: "Лена" };
const root = {
  id: "cb09bf3e-5768-44aa-81e1-bc293fa27d50", text: "Есть ли перевод?", parentId: null,
  depth: 0, status: "Active", canReply: true, hasReplies: false,
  createdAt: "2026-12-26T19:20:00Z", author,
};
const reply = {
  ...root, id: "abc18aeb-3aaa-4402-9fb0-8d66bc9527e4", parentId: root.id,
  depth: 1,
  createdAt: "2026-12-26T19:20:00.000001Z",
  text: "<b>Нашёл издание</b>\n" + "Я".repeat(300),
};

type Item = typeof root | typeof reply;

function read(route: Route, items: Item[], status = 200) {
  const { pathname, searchParams } = new URL(route.request().url());
  const parents = new Set(items.map(item => item.parentId));
  const present = (item: Item) => ({ ...item, hasReplies: item.hasReplies || parents.has(item.id) });
  if (pathname === collection + "/context") {
    const branch: Item[] = [];
    let id = searchParams.get("commentId");
    while (id && branch.length < 50) {
      const item = items.find(value => value.id === id);
      if (!item) return route.fulfill({ status: 404 });
      branch.push(item);
      id = item.parentId;
    }
    return route.fulfill({ status, json: branch.map(present) });
  }
  if (pathname !== collection + "/page") {
    const item = items.find(item => pathname === collection + "/" + item.id);
    return item ? route.fulfill({ json: present(item) }) : route.fulfill({ status: 404 });
  }
  const offset = Number(searchParams.get("cursor"));
  const level = items.filter(item => item.parentId === searchParams.get("parentId"));
  const page = level.slice(offset, offset + 20);
  const nextCursor = level.length > offset + 20 ? String(offset + 20) : null;
  return route.fulfill({ status, json: { items: page.map(present), nextCursor } });
}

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
  let reads = 0;
  await page.route(api, async route => {
    if (route.request().method() === "GET") {
      reads++;
      return read(route, items.slice(0, submitted.length));
    }
    submitted.push(route.request().postDataJSON());
    await saved.promise;
    await route.fulfill({ status: 201, json: items[submitted.length - 1] });
  });
  await page.goto(path);
  await expect(page.getByText("Пока нет комментариев.")).toBeVisible();
  const initialReads = reads;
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
  expect(reads).toBe(initialReads);
  await expect(page.locator(".comments h2 span")).toHaveText("Загружено 2");
  expect(submitted).toEqual([{ text: root.text, parentId: null }, { text: reply.text, parentId: root.id }]);
  await page.reload();
  await expect(page.getByRole("region", { name: "Комментарии", exact: true })).toBeVisible();
  await expect(page.getByRole("listitem")).toHaveCount(1);
  await page.getByRole("button", { name: "Показать ответы" }).press("Enter");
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
    await read(route, [root], status);
  });
  await page.goto(path);
  await expect(page.getByText("Загружаем комментарии…")).toBeVisible();
  loading.resolve();
  await expect(page.getByText("Не удалось загрузить комментарии.")).toBeVisible();
  status = 200;
  await page.getByRole("button", { name: "Повторить загрузку" }).click();
  await expect(page.getByText(root.text)).toBeVisible();
  await expect(page.getByRole("main").getByRole("link", { name: "Войти" })).toHaveAttribute("href", "/login");
  await expect(page.getByRole("textbox")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Ответить" })).toHaveAttribute("aria-haspopup", "dialog");
  status = 404;
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
  await expect(page.getByText("Обсуждение недоступно.")).toBeVisible();
  await expect(page.getByText(root.text)).toHaveCount(0);
});

test("неполное обсуждение и ошибка проверки сессии не разрешают отправку", async ({ page }) => {
  let valid = false;
  await page.route(api, route => valid ? read(route, [root, reply])
    : route.fulfill({ json: { items: [reply], nextCursor: null } }));
  await page.route(session, route => route.fulfill({ status: valid ? 200 : 500, json: author }));
  const sessionFailure = page.waitForResponse(response => response.url().endsWith("/api/identity/session"));
  await page.goto(path);
  await sessionFailure;
  await expect(page.getByText("Не удалось загрузить комментарии.")).toBeVisible();
  await expect(page.getByRole("textbox")).toHaveCount(0);
  valid = true;
  await page.getByRole("button", { name: "Повторить загрузку" }).click();
  await expect(page.getByText("Не удалось проверить сессию.")).toBeVisible();
  await page.getByRole("button", { name: "Показать ответы" }).press("Enter");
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
    if (route.request().method() === "GET") return read(route, [root]);
    expired = true;
    return route.fulfill({ status: 401 });
  });
  await page.goto(path);
  await page.getByRole("button", { name: "Ответить" }).click();
  const draft = page.getByLabel("Ваш ответ");
  await draft.fill(reply.text);
  await draft.evaluate((field: HTMLTextAreaElement) => field.setSelectionRange(3, 10));
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await expect(draft).toBeFocused();
  await expect(draft).toHaveValue(reply.text);
  expect(await draft.evaluate((field: HTMLTextAreaElement) => [field.selectionStart, field.selectionEnd])).toEqual([3, 10]);
  user = other;
  await page.evaluate(() => {
    const channel = new BroadcastChannel("imageboard.account");
    channel.postMessage("session");
    channel.close();
  });
  await expect(page.getByLabel("Ваш комментарий")).toHaveValue("");
  await page.getByLabel("Ваш комментарий").fill("Ещё один");
  await page.getByRole("button", { name: "Отправить комментарий" }).click();
  await expect(page.getByRole("main").getByRole("link", { name: "Войти" })).toBeVisible();
  await expect(page.getByRole("textbox")).toHaveCount(0);
});

test("обрыв тела входа после смены cookie сбрасывает чужой черновик в соседней вкладке", async ({ page, context }) => {
  let writes = 0;
  await page.route(api, route => {
    if (route.request().method() === "POST") writes++;
    return read(route, [root]);
  });
  await page.route(session, async route => {
    const cookie = await route.request().headerValue("cookie");
    return route.fulfill({ json: cookie?.includes("ImageBoard.Session=second") ? other : author });
  });
  await page.goto(path);
  await page.getByRole("button", { name: "Ответить" }).click();
  await page.getByLabel("Ваш ответ").fill("Текст первого пользователя");

  const login = await context.newPage();
  await login.route(session, async route => {
    if (route.request().method() === "POST") {
      return route.fulfill({ status: 200, body: "{", headers: {
        "Set-Cookie": "ImageBoard.Session=second; Path=/; HttpOnly; SameSite=Strict",
      } });
    }
    const cookie = await route.request().headerValue("cookie");
    return cookie?.includes("ImageBoard.Session=second")
      ? route.fulfill({ json: { ...other, username: "second" } })
      : route.fulfill({ status: 401 });
  });
  await login.route("**/api/users/*/profile", route => route.fulfill({ json: other }));
  await login.goto("/login");
  await login.getByLabel("Имя пользователя").fill("second");
  await login.getByLabel("Пароль", { exact: true }).fill("Synthetic password 18");
  await login.getByRole("button", { name: "Войти", exact: true }).click();
  await expect(page.getByLabel("Ваш комментарий")).toHaveValue("");
  await expect(login.getByRole("heading", { name: "Вы вошли" })).toBeVisible();
  expect(writes).toBe(0);
});

test("смена аккаунта без уведомления блокирует запись и не повторяет POST", async ({ page }) => {
  let user = author;
  const expectedUsers: (string | null)[] = [];
  await page.route(session, route => route.fulfill({ json: user }));
  await page.route(api, async route => {
    if (route.request().method() === "GET") return read(route, []);
    expectedUsers.push(await route.request().headerValue("X-Expected-User-Id"));
    return route.fulfill({ status: 409 });
  });
  await page.goto(path);
  const draft = page.getByLabel("Ваш комментарий");
  await draft.fill("Чужой черновик");
  user = other;
  await page.getByRole("button", { name: "Отправить комментарий" }).click();
  await expect(draft).toHaveValue("");
  await expect(page.getByText("Аккаунт изменился. Комментарий не отправлен.")).toBeVisible();
  await expect(page.getByText("Пока нет комментариев.")).toBeVisible();
  await draft.fill("Текст второго пользователя");
  await expect(page.getByText("Аккаунт изменился. Комментарий не отправлен.")).toHaveCount(0);
  expect(expectedUsers).toEqual([author.userId]);
});

for (const status of [403, 404]) {
  test(`скрытие поста при отправке убирает текст и автора после ${status}`, async ({ page }) => {
    let hidden = false;
    await page.route(`**/api${path}`, route => hidden ? route.fulfill({ status }) : route.fallback());
    await page.route(api, route => {
      if (route.request().method() === "POST") hidden = true;
      return hidden ? route.fulfill({ status }) : read(route, [root]);
    });
    await page.goto(path);
    await expect(page.getByText("Книжные новинки")).toBeVisible();
    await page.getByLabel("Ваш комментарий").fill("Новая реплика");
    await page.getByRole("button", { name: "Отправить комментарий" }).click();
    await expect(page.getByRole("heading", { name: "Пост недоступен" })).toBeVisible();
    await expect(page.getByText("Книжные новинки")).toHaveCount(0);
    await expect(page.getByText(other.displayName)).toHaveCount(0);
    await expect(page.getByText(root.text)).toHaveCount(0);
    await expect(page.getByRole("textbox")).toHaveCount(0);
  });
}

for (const submitting of [false, true]) {
  test(`сбой чтения поста при восстановлении сохраняет ${submitting ? "подтверждение записи" : "черновик ответа"}`, async ({ page }) => {
    let failed = false;
    let saved = false;
    let writes = 0;
    const save = Promise.withResolvers<void>();
    await page.route(`**/api${path}`, route => failed ? route.fulfill({ status: 500 }) : route.fallback());
    await page.route(api, async route => {
      if (route.request().method() === "GET") return read(route, saved ? [root, reply] : [root]);
      writes++;
      await save.promise;
      saved = true;
      await route.fulfill({ status: 201, json: reply });
    });
    await page.goto(path);
    await page.getByRole("button", { name: "Ответить" }).click();
    await page.getByLabel("Ваш ответ").fill(reply.text);
    if (submitting) {
      await page.getByRole("button", { name: "Отправить ответ" }).click();
      await expect.poll(() => writes).toBe(1);
    }
    failed = true;
    await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
    await expect(page.getByText("Не удалось загрузить пост.")).toBeVisible();
    await expect(page.getByRole("textbox")).toHaveCount(0);
    await expect(page.getByText(root.text)).not.toBeVisible();
    save.resolve();
    if (submitting) await expect.poll(() => saved).toBe(true);
    failed = false;
    await page.getByRole("button", { name: "Попробовать ещё раз" }).click();
    if (submitting) {
      await expect(page.getByText("Ответ сохранён.", { exact: true })).toBeVisible();
      await expect(page.locator(`#comment-${reply.id}`)).toBeFocused();
    } else {
      await expect(page.getByLabel("Ваш ответ")).toHaveValue(reply.text);
      await expect(page.getByRole("link", { name: /Ответ ·/ })).toHaveAttribute("href", `#comment-${root.id}`);
    }
    expect(writes).toBe(submitting ? 1 : 0);
  });
}

test("исчезновение родителя оставляет видимыми пост и черновик без повторной записи", async ({ page }) => {
  let writes = 0;
  await page.route(api, route => {
    if (route.request().method() === "GET") return read(route, writes ? [] : [root]);
    writes++;
    return route.fulfill({ status: 404 });
  });
  await page.goto(path);
  await page.getByRole("button", { name: "Ответить" }).click();
  await page.getByLabel("Ваш ответ").fill("Текст ответа");
  await page.getByRole("button", { name: "Отправить ответ" }).click();
  await expect(page.getByText("Исходный комментарий недоступен.", { exact: true })).toBeVisible();
  await expect(page.getByText("Книжные новинки")).toBeVisible();
  await expect(page.getByLabel("Ваш ответ")).toHaveValue("Текст ответа");
  await expect(page.getByRole("button", { name: "Отправить ответ" })).toBeDisabled();
  expect(writes).toBe(1);
});

test("ошибки записи сохраняют ответ, неполное тело 201 вызывает только повтор чтения", async ({ page }) => {
  let writes = 0;
  const reads: string[] = [];
  const older = { ...reply, id: other.userId, author: other, text: "Уже опубликованный ответ", createdAt: root.createdAt };
  await page.route(api, route => {
    if (route.request().method() === "GET") {
      if (writes === 3) reads.push(new URL(route.request().url()).search);
      return read(route, writes === 3 ? [root, older, reply] : [root]);
    }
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
  await expect(page.getByText("Ответ сохранён.", { exact: true })).toBeVisible();
  await expect(page.getByLabel("Ваш комментарий")).toHaveValue("");
  const row = page.locator(".comments li#comment-" + reply.id);
  await expect(row.getByText(reply.text)).toBeVisible();
  await expect(row).not.toBeFocused();
  await expect(page.locator(".comments li#comment-" + older.id)).not.toBeFocused();
  await expect(page.getByRole("button", { name: "Свернуть ответы" })).toHaveAttribute("aria-expanded", "true");
  expect(reads).toEqual(["?parentId=" + root.id]);
  expect(writes).toBe(3);
});

for (const state of ["закрыта", "прочитана", "загружается"]) {
  test(`без ID и Location повторяется только чтение ответов, ветка ${state}`, async ({ page }) => {
    const older = { ...reply, text: "Уже опубликованный ответ", author: other };
    const created = { ...reply, id: author.userId, text: "Только что отправлено" };
    const stale = Promise.withResolvers<void>();
    let writes = 0;
    let reads = 0;
    const queries: string[] = [];
    await page.route(api, async route => {
      if (route.request().method() === "POST") {
        writes++;
        return route.fulfill({ status: 201, body: "{" });
      }
      const url = new URL(route.request().url());
      if (url.searchParams.has("parentId")) {
        queries.push(url.search);
        if (!writes && state === "загружается") await stale.promise;
        else if (writes && ++reads === 1) return route.fulfill({ status: 500 });
        else if (writes) return read(route, [root, older, created]);
      }
      return read(route, [root, older]);
    });
    await page.goto(path);
    if (state !== "закрыта") {
      await page.getByRole("button", { name: "Показать ответы" }).press("Enter");
      await expect.poll(() => queries.length).toBe(1);
      if (state === "прочитана") await expect(page.getByText(older.text)).toBeVisible();
    }
    await page.locator("#comment-" + root.id).getByRole("button", { name: "Ответить" }).press("Enter");
    await page.getByLabel("Ваш ответ").fill(created.text);
    await page.getByRole("button", { name: "Отправить ответ" }).press("Enter");
    await expect(page.getByText("Ответ сохранён.", { exact: true })).toBeVisible();
    await expect(page.getByLabel("Ваш комментарий")).toHaveValue("");
    stale.resolve();
    await expect(page.getByText("Не удалось загрузить ответы.")).toBeVisible();
    await expect(page.getByText(older.text)).toHaveCount(state === "прочитана" ? 1 : 0);
    await page.getByRole("button", { name: "Повторить загрузку" }).press("Enter");
    await expect(page.locator("#comment-" + created.id)).toContainText(created.text);
    await expect(page.locator("#comment-" + older.id)).toContainText(older.text);
    expect(queries).toEqual(Array(state === "закрыта" ? 2 : 3).fill("?parentId=" + root.id));
    expect(writes).toBe(1);
  });
}

test("локальная вставка использует точное время сервера, сохраняет строки и исключает дубли", async ({ page }) => {
  const later = { ...root, id: other.userId, createdAt: "2026-12-26T19:20:00.000002Z", text: "Позже" };
  await page.route(api, route => route.request().method() === "GET"
    ? read(route, [root, later]) : route.fulfill({ status: 201, json: reply }));
  await page.goto(path);
  const first = page.getByRole("listitem").first();
  await expect(first).toContainText(root.text);
  const original = await first.elementHandle();
  for (let i = 0; i < 2; i++) {
    await first.getByRole("button", { name: "Ответить" }).click();
    await page.getByLabel("Ваш ответ").fill(` ${reply.text} `);
    await page.getByRole("button", { name: "Отправить ответ" }).click();
    await expect(page.getByLabel("Ваш комментарий")).toHaveValue("");
    await expect(page.getByRole("listitem").nth(1)).toBeFocused();
    await expect(page.locator(".comments li p")).toHaveText([root.text, reply.text, later.text]);
    expect(await original.evaluate(element => element.isConnected)).toBe(true);
  }
});

test("старый ответ с id вызывает только чтение и сохраняет фокус", async ({ page }) => {
  let writes = 0;
  await page.route(api, route => {
    if (route.request().method() === "GET") return read(route, writes ? [root] : []);
    writes++;
    return route.fulfill({ status: 201, json: { id: root.id } });
  });
  await page.goto(path);
  await page.getByLabel("Ваш комментарий").fill(root.text);
  await page.getByRole("button", { name: "Отправить комментарий" }).click();
  await expect(page.getByRole("listitem")).toBeFocused();
  expect(writes).toBe(1);
});

test("при восстановлении из кеша истории чтение до записи не затирает отправленный комментарий", async ({ page }) => {
  const write = Promise.withResolvers<void>();
  const stale = Promise.withResolvers<void>();
  const started = Promise.withResolvers<void>();
  let state = "initial";
  await page.route(api, async route => {
    if (route.request().method() === "POST") {
      state = "submitting";
      await write.promise;
      state = "saved";
      return route.fulfill({ status: 201, json: root });
    }
    if (state === "submitting") {
      started.resolve();
      await stale.promise;
      return read(route, []);
    }
    return read(route, state === "saved" ? [root] : []);
  });
  await page.goto(path);
  await page.getByLabel("Ваш комментарий").fill(root.text);
  await page.getByRole("button", { name: "Отправить комментарий" }).click();
  await expect.poll(() => state).toBe("submitting");
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
  await started.promise;
  write.resolve();
  await expect(page.getByRole("listitem")).toBeFocused();
  stale.resolve();
  await expect(page.locator(".comments li p")).toHaveText([root.text]);
});

for (const [status, retryFails] of [[500, false], [500, true], [403, false], [404, false]] as const) {
  test(`чтение вернуло ${status} до успешной записи${retryFails ? ", повторное чтение недоступно" : ""}`, async ({ page }) => {
    let writes = 0;
    let refreshes = 0;
    const write = Promise.withResolvers<void>();
    await page.route(api, async route => {
      if (route.request().method() === "POST") {
        writes++;
        await write.promise;
        return route.fulfill({ status: 201, json: root });
      }
      if (!writes) return read(route, []);
      if (++refreshes === 1 || (retryFails && refreshes === 2)) return route.fulfill({ status });
      return read(route, [root]);
    });
    await page.goto(path);
    await page.getByLabel("Ваш комментарий").fill(root.text);
    await page.getByRole("button", { name: "Отправить комментарий" }).click();
    await expect.poll(() => writes).toBe(1);
    await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
    const denied = page.getByText("Обсуждение недоступно.");
    await expect(status === 500 ? page.getByText("Не удалось загрузить комментарии.") : denied).toBeVisible();
    write.resolve();
    await expect(page.getByText("Комментарий сохранён.", { exact: true })).toBeVisible();
    if (retryFails) {
      await expect.poll(() => refreshes).toBe(2);
      await expect(page.getByText("Не удалось загрузить комментарии.")).toBeVisible();
      await page.getByRole("button", { name: "Повторить загрузку" }).click();
      await expect(page.getByRole("listitem")).toBeFocused();
      expect(refreshes).toBe(3);
    } else if (status === 500) {
      await expect(page.getByRole("listitem")).toBeFocused();
      await expect(page.locator(".comments li p")).toHaveText([root.text]);
      await expect(page.getByLabel("Ваш комментарий")).toHaveValue("");
      expect(refreshes).toBe(2);
    } else {
      await expect(denied).toBeVisible();
      await expect(page.getByText(root.text)).toHaveCount(0);
      expect(refreshes).toBe(1);
    }
    expect(writes).toBe(1);
  });
}

for (const variant of ["API", "веб-клиент"]) {
  test(`обрыв тела 201 раскрывает ветку и фокусирует ответ по Location (${variant})`, async ({ page }) => {
    const items = Array.from({ length: 110 }, (_, index) => ({
      ...root, id: `30000000-0000-4000-8000-${String(index).padStart(12, "0")}`,
    }));
    const created = { ...reply, parentId: items[0].id };
    let writes = 0;
    await page.route(api, route => {
      if (route.request().method() === "GET") return read(route, writes ? [...items, created] : items);
      writes++;
      const location = variant === "API" ? `/api${path}/comments/${created.id}` : `${path}#comment-${created.id}`;
      return route.fulfill({ status: 201, headers: { Location: location }, body: "{" });
    });
    await page.goto(path);
    for (let i = 0; i < 5; i++) await page.getByRole("button", { name: "Показать ещё комментарии" }).press("Enter");
    await page.locator(".thread-viewport").evaluate(el => { el.scrollTop = 0; });
    await page.locator("#comment-" + items[0].id).getByRole("button", { name: "Ответить" }).click();
    await page.getByLabel("Ваш ответ").fill(created.text);
    await page.getByRole("button", { name: "Отправить ответ" }).click();
    const row = page.locator(`#comment-${created.id}`);
    await expect(row).toBeFocused();
    await expect(row).toBeInViewport();
    await expect(page.locator(".comments h2 span")).toHaveText("Загружено 111");
    expect(writes).toBe(1);
  });
}

for (const [source, location] of [
  ["другой пост", `/api/posts/${other.userId}/comments/${root.id}`],
  ["другой сайт", `https://example.test/api${path}/comments/${root.id}`],
]) {
  test(`при обрыве 201 игнорируется посторонний Location (${source})`, async ({ page }) => {
    let writes = 0;
    await page.route(api, route => {
      if (route.request().method() === "GET") return read(route, writes ? [root] : []);
      writes++;
      return route.fulfill({ status: 201, headers: { Location: location }, body: "{" });
    });
    await page.goto(path);
    await page.getByLabel("Ваш комментарий").fill("Ещё одна реплика");
    await page.getByRole("button", { name: "Отправить комментарий" }).click();
    await expect(page.getByText("Комментарий сохранён.", { exact: true })).toBeVisible();
    await expect(page.getByRole("listitem")).toContainText(root.text);
    await expect(page.getByRole("listitem")).not.toBeFocused();
    expect(writes).toBe(1);
  });
}

test("большое обсуждение раскрывает скрытый ответ, возвращает фокус и не монтирует весь список", async ({ page }) => {
  const roots = Array.from({ length: 1000 }, (_, index) => ({
    ...root, id: `30000000-0000-4000-8000-${String(index).padStart(12, "0")}`, text: `Ветка ${index}`,
  }));
  const parent = roots[850];
  const children = Array.from({ length: 80 }, (_, index) => ({
    ...reply, id: `40000000-0000-4000-8000-${String(index).padStart(12, "0")}`,
    parentId: parent.id, text: `Реплика ${index} ` + "Текст ".repeat(index % 2 ? 80 : 1),
  }));
  const items = [...roots, ...children];
  const created = { ...reply, parentId: parent.id, createdAt: "2026-12-26T19:21:00Z" };
  await page.route(api, route => route.request().method() === "GET"
    ? read(route, items) : route.fulfill({ status: 201, json: created }));
  await page.goto(`${path}#comment-${children[79].id}`);
  const last = page.locator(`#comment-${children[79].id}`);
  await expect(last).toBeFocused();
  await expect(last).toBeInViewport();
  await expect(page.locator(".comments h2 span")).toHaveText("Загружено 22");
  for (let i = 0; i < 4; i++) await page.getByRole("button", { name: "Показать ещё ответы" }).press("Enter");
  await expect(page.locator(".comments h2 span")).toHaveText("Загружено 101");
  await page.evaluate(() => window.dispatchEvent(new Event("hashchange")));
  await expect(last).toBeFocused();
  const height = await last.evaluate(item => item.getBoundingClientRect().height);
  await page.addStyleTag({ content: ":root { font-size: 125% }" });
  await expect.poll(() => page.locator(".thread-viewport li").evaluateAll(items => {
    const boxes = items.map(item => item.getBoundingClientRect());
    return boxes.length > 1 && boxes.every((box, i) => !i || box.top >= boxes[i - 1].bottom - 1);
  })).toBe(true);
  await expect(last).toBeFocused();
  const reads: string[] = [];
  page.on("request", request => {
    if (new URL(request.url()).pathname.startsWith("/api/")) reads.push(request.url());
  });
  await expect.poll(() => last.evaluate(item => item.getBoundingClientRect().height)).toBeGreaterThan(height);
  await expect(last).toBeInViewport();
  const viewport = page.locator(".thread-viewport");
  const scroll = await viewport.evaluate(element => element.scrollTop);
  expect(scroll).toBeGreaterThan(0);
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await expect(last).toBeFocused();
  await expect(last).toBeInViewport();
  expect(await viewport.evaluate(element => element.scrollTop)).toBe(scroll);
  expect(reads).toEqual([]);
  await last.getByRole("link", { name: /В ответ на комментарий/ }).press("Enter");
  const row = page.locator(`#comment-${parent.id}`);
  await expect(row).toBeFocused();
  await expect(row).toBeInViewport();
  await row.getByRole("button", { name: "Свернуть ответы" }).press("Enter");
  await expect(row.getByRole("button", { name: "Показать ответы" })).toHaveAttribute("aria-expanded", "false");
  await row.getByRole("button", { name: "Ответить" }).press("Enter");
  await page.getByLabel("Ваш ответ").fill(created.text);
  await page.getByRole("button", { name: "Отправить ответ" }).press("Enter");
  const posted = page.locator(`#comment-${created.id}`);
  await expect(posted).toBeFocused();
  await expect(posted).toBeInViewport();
  await expect(page.locator(".comments h2 span")).toHaveText("Загружено 102");
  expect(await page.locator(".comments li").count()).toBeLessThan(50);
  await posted.getByRole("link", { name: /В ответ на комментарий/ }).press("Enter");
  await expect(row).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

for (const anchor of [true, false]) {
  test(`DVP-111 возврат со входа, якорь ${anchor}`, async ({ page }) => {
    await page.route(session, route => route.fulfill({ status: 401 }));
    await page.route(api, route => read(route, [root, reply]));
    await page.goto(path);
    const parent = page.locator("#comment-" + root.id);
    if (anchor) {
      await page.getByRole("button", { name: "Показать ответы" }).press("Enter");
      const link = page.getByRole("link", { name: /В ответ на комментарий/ });
      for (let i = 0; i < 2; i++) {
        await link.press("Enter");
        await expect(parent).toBeFocused();
      }
    }
    await page.getByRole("main").getByRole("link", { name: "Войти", exact: true }).press("Enter");
    for (let i = 0; i < 2; i++) {
      await expect(page.getByLabel("Имя пользователя")).toBeVisible();
      await page.goBack();
      await expect(page).toHaveURL(path + (anchor ? "#comment-" + root.id : ""));
      await expect(page).toHaveTitle(/Пост/);
      await expect(page.locator("h1")).toHaveText("Пост без сообщества");
      await expect(page.getByText("Книжные новинки")).toBeVisible();
      await expect(page.getByLabel("Имя пользователя")).toHaveCount(0);
      if (anchor) await expect(parent).toBeFocused();
      if (!i) await page.goForward();
    }
    if (anchor) {
      await page.goBack();
      await expect(page).toHaveURL(path);
    }
  });
}

test("DVP-123 при переходе через порог новая реплика получает фокус без перечитывания", async ({ page }) => {
  const items = Array.from({ length: 100 }, (_, i) => ({
    ...root, id: `30000000-0000-4000-8000-${String(i).padStart(12, "0")}`, text: "Ветка " + i,
  }));
  const requests: string[] = [];
  await page.route(api, route => {
    requests.push(route.request().method());
    return route.request().method() === "GET"
      ? read(route, items)
      : route.fulfill({ status: 201, json: { ...reply, parentId: items[99].id } });
  });
  await page.goto(path);
  for (let i = 0; i < 4; i++) await page.getByRole("button", { name: "Показать ещё комментарии" }).press("Enter");
  const parent = page.locator("#comment-" + items[99].id);
  await parent.getByRole("button", { name: "Ответить" }).press("Enter");
  await page.getByLabel("Ваш ответ").fill(reply.text);
  requests.length = 0;
  await page.getByRole("button", { name: "Отправить ответ" }).press("Enter");
  const added = page.locator(".thread-viewport #comment-" + reply.id);
  await expect(added).toBeFocused();
  await expect(added).toBeInViewport();
  await added.getByRole("link", { name: /В ответ на комментарий/ }).press("Enter");
  await expect(parent).toBeFocused();
  expect(requests).toEqual(["POST"]);
});

test("страницы корней и ответов независимы, повтор сохраняет фокус, черновик и открытую ветку", async ({ page }) => {
  const second = { ...root, id: other.userId, text: "Другая ветка", createdAt: "2026-12-27T00:00:00Z" };
  const next = { ...reply, id: author.userId, text: "Второй ответ", createdAt: second.createdAt };
  const reads: (string | null)[][] = [];
  let failed = false;
  await page.route(api, route => {
    const url = new URL(route.request().url());
    const parent = url.searchParams.get("parentId");
    const cursor = url.searchParams.get("cursor");
    reads.push([url.pathname, parent, cursor]);
    if (parent && cursor && !failed) {
      failed = true;
      return route.fulfill({ status: 500 });
    }
    return route.fulfill({ json: parent
      ? { items: cursor ? [next] : [reply], nextCursor: cursor ? null : "ответ/+==" }
      : { items: cursor ? [second] : [{ ...root, hasReplies: true }], nextCursor: cursor ? null : "корни/+==" } });
  });
  await page.goto(path);
  const first = page.locator("#comment-" + root.id);
  await first.getByRole("button", { name: "Ответить" }).press("Enter");
  await page.getByLabel("Ваш ответ").fill("Черновик");
  const endpoint = collection + "/page";
  expect(reads.length).toBeGreaterThan(0);
  for (const request of reads) expect(request).toEqual([endpoint, null, null]);
  reads.length = 0;
  await first.getByRole("button", { name: "Показать ответы" }).press("Enter");
  await expect(page.locator("#comment-" + reply.id)).toBeFocused();
  await page.getByRole("button", { name: "Показать ещё комментарии" }).press("Enter");
  await expect(page.locator("#comment-" + second.id)).toBeFocused();
  await page.getByRole("button", { name: "Показать ещё ответы" }).press("Enter");
  await expect(page.getByRole("region", { name: "Комментарии" }).getByRole("alert")).toBeVisible();
  await expect(page.getByText(reply.text)).toBeVisible();
  const retry = page.getByRole("button", { name: "Повторить загрузку" });
  await expect(retry).toBeFocused();
  await retry.press("Enter");
  await expect(page.locator("#comment-" + next.id)).toBeFocused();
  await first.getByRole("button", { name: "Свернуть ответы" }).press("Enter");
  await expect(page.getByText(next.text)).toHaveCount(0);
  await first.getByRole("button", { name: "Показать ответы" }).press("Enter");
  await expect(page.locator(".comments li p")).toHaveText([root.text, reply.text, next.text, second.text]);
  await expect(page.getByLabel("Ваш ответ")).toHaveValue("Черновик");
  expect(reads).toEqual([[endpoint, root.id, null], [endpoint, null, "корни/+=="],
    [endpoint, root.id, "ответ/+=="], [endpoint, root.id, "ответ/+=="]]);
});

for (const loading of [true, false]) {
  test(`новый ответ остаётся один раз, когда чтение ветки ${loading ? "задержано" : "ещё не началось"}`, async ({ page }) => {
    const wait = Promise.withResolvers<void>();
    const created = { ...reply, text: "Мой ответ", createdAt: "2026-12-26T19:20:00.000003Z" };
    const older = { ...reply, text: "Раньше", id: other.userId };
    const requests: string[] = [];
    await page.route(api, async route => {
      const request = route.request();
      if (request.method() === "POST") {
        requests.push("POST");
        return route.fulfill({ status: 201, json: created });
      }
      if (new URL(request.url()).searchParams.has("parentId")) {
        requests.push("GET");
        await wait.promise;
        return route.fulfill({ json: { items: [older, created], nextCursor: null } });
      }
      return read(route, [{ ...root, hasReplies: true }]);
    });
    await page.goto(path);
    if (loading) {
      await page.getByRole("button", { name: "Показать ответы" }).press("Enter");
      await expect(page.getByText("Загружаем ответы…")).toBeVisible();
    }
    await page.getByRole("button", { name: "Ответить" }).press("Enter");
    await page.getByLabel("Ваш ответ").fill(created.text);
    await page.getByRole("button", { name: "Отправить ответ" }).press("Enter");
    const posted = page.locator("#comment-" + created.id);
    await expect(posted).toBeFocused();
    expect(requests).toEqual(loading ? ["GET", "POST"] : ["POST"]);
    if (!loading) await page.getByRole("button", { name: "Показать ещё ответы" }).press("Enter");
    wait.resolve();
    await expect(page.locator(".comments li p")).toHaveText([root.text, older.text, created.text]);
    await expect(loading ? posted : page.locator("#comment-" + older.id)).toBeFocused();
    expect(requests).toEqual(loading ? ["GET", "POST"] : ["POST", "GET"]);
  });
}

test("глубокая ссылка восстанавливает путь с пятью отступами и соблюдает запрет ответа", async ({ page }) => {
  const branch = [root as Item];
  for (let depth = 1; depth <= 7; depth++) {
    branch.push({ ...reply, id: `30000000-0000-4000-8000-${String(depth).padStart(12, "0")}`,
      parentId: branch[depth - 1].id, depth, text: "Ответ " + depth, canReply: depth < 7 });
  }
  await page.route(api, route => read(route, branch));
  await page.goto(path + "#comment-" + branch[7].id);
  const last = page.locator("#comment-" + branch[7].id);
  await expect(last).toBeFocused();
  await expect(last.getByRole("button", { name: "Ответить" })).toHaveCount(0);
  await expect(last.getByText(/достигнут предел/i)).toBeVisible();
  const offsets = await page.locator(".comments li .reading-text").evaluateAll(items =>
    items.map(item => item.getBoundingClientRect().left));
  expect(offsets).toHaveLength(8);
  for (let i = 1; i <= 5; i++) expect(offsets[i]).toBeGreaterThan(offsets[i - 1]);
  expect(offsets.slice(6)).toEqual([offsets[5], offsets[5]]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("автор удаляет только своё после подтверждения, обе заглушки сохраняют контекст", async ({ page }) => {
  const child = { ...reply, author: other, text: "Чужой ответ" };
  const hidden = { ...reply, id: other.userId, status: "DeletedByModerator", text: "Недоступный текст" };
  const writes: (string | null)[][] = [];
  const wait = Promise.withResolvers<void>();
  await page.route(api, async route => {
    const request = route.request();
    if (request.method() === "GET") {
      return read(route, [writes.length ? { ...root, status: "DeletedByAuthor" } : root, child, hidden]);
    }
    writes.push([request.method(), new URL(request.url()).pathname, await request.headerValue("X-Expected-User-Id")]);
    await wait.promise;
    return route.fulfill({ status: 204 });
  });
  await page.goto(path);
  await page.getByRole("button", { name: "Показать ответы" }).press("Enter");
  await expect(page.getByText("Комментарий удалён модератором")).toBeVisible();
  await expect(page.getByText(hidden.text)).toHaveCount(0);
  const remove = page.getByRole("button", { name: "Удалить", exact: true });
  await expect(remove).toHaveCount(1);
  page.once("dialog", dialog => dialog.dismiss());
  await remove.press("Enter");
  expect(writes).toEqual([]);
  page.once("dialog", dialog => dialog.accept());
  await remove.dblclick();
  await expect(remove).toBeDisabled();
  wait.resolve();
  const parent = page.locator("#comment-" + root.id);
  await expect(parent).toBeFocused();
  await expect(parent).toContainText("Комментарий удалён пользователем");
  await expect(parent).not.toContainText(root.text);
  await expect(remove).toHaveCount(0);
  await expect(page.getByText(child.text)).toBeVisible();
  await parent.getByRole("button", { name: "Ответить" }).press("Enter");
  await expect(page.getByLabel("Ваш ответ")).toBeFocused();
  expect(writes).toEqual([["DELETE", collection + "/" + root.id, author.userId]]);
});

test("смена аккаунта при удалении сбрасывает права и черновик без повтора DELETE", async ({ page }) => {
  let user = author;
  let writes = 0;
  await page.route(session, route => route.fulfill({ json: user }));
  await page.route(api, route => {
    if (route.request().method() === "GET") return read(route, [root]);
    writes++;
    user = other;
    return route.fulfill({ status: 409 });
  });
  await page.goto(path);
  const draft = page.getByLabel("Ваш комментарий");
  await draft.fill("Личный текст");
  page.once("dialog", dialog => dialog.accept());
  await page.getByRole("button", { name: "Удалить" }).press("Enter");
  await expect(page.getByRole("region", { name: "Комментарии" }).getByRole("alert")).toContainText("Аккаунт изменился");
  await expect(draft).toHaveValue("");
  await expect(page.getByRole("button", { name: "Удалить" })).toHaveCount(0);
  await expect(page.getByText(root.text)).toBeVisible();
  expect(writes).toBe(1);
});

test("запоздалое чтение не раскрывает свёрнутую ветку и не забирает фокус", async ({ page }) => {
  const wait = Promise.withResolvers<void>();
  const requests: string[] = [];
  await page.route(api, async route => {
    if (new URL(route.request().url()).searchParams.has("parentId")) {
      requests.push(route.request().url());
      await wait.promise;
    }
    return read(route, [root, reply]);
  });
  await page.goto(path);
  const show = page.getByRole("button", { name: "Показать ответы" });
  await show.press("Enter");
  await expect(page.getByText("Загружаем ответы…")).toBeVisible();
  await page.getByRole("button", { name: "Свернуть ответы" }).press("Enter");
  wait.resolve();
  await expect(page.locator(".comments h2 span")).toHaveText("Загружено 2");
  await expect(show).toBeFocused();
  await expect(page.getByText(reply.text)).toHaveCount(0);
  await show.press("Enter");
  await expect(page.getByText(reply.text)).toBeVisible();
  expect(requests).toHaveLength(1);
});

test("два запроса контекста открывают сотый уровень и сохраняют удалённого родителя", async ({ page }) => {
  const branch = [root as Item];
  for (let depth = 1; depth <= 100; depth++) {
    branch.push({ ...reply, id: `30000000-0000-4000-8000-${String(depth).padStart(12, "0")}`,
      parentId: branch[depth - 1].id, depth, text: "Ответ " + depth, canReply: depth < 100 });
  }
  branch[99] = { ...branch[99], author: other, status: "DeletedByModerator" };
  const reads: string[] = [];
  await page.route(api, route => {
    const url = new URL(route.request().url());
    if (url.pathname !== collection + "/page") reads.push(url.pathname + url.search);
    return read(route, branch);
  });
  await page.goto(path + "#comment-" + branch[100].id);
  const last = page.locator("#comment-" + branch[100].id);
  await expect(last).toBeFocused({ timeout: 10000 });
  await expect(last).toBeInViewport();
  await expect(page.locator(".comments h2 span")).toHaveText("Загружено 101");
  expect(reads).toEqual([collection + "/context?commentId=" + branch[100].id,
    collection + "/context?commentId=" + branch[50].id]);
  await expect(last.getByRole("button", { name: "Ответить" })).toHaveCount(0);
  await last.getByRole("link", { name: /В ответ на комментарий/ }).press("Enter");
  const parent = page.locator("#comment-" + branch[99].id);
  await expect(parent).toBeFocused();
  await expect(parent.getByRole("link", { name: other.displayName })).toHaveAttribute("href", "/users/" + other.userId);
  await expect(parent).toContainText("Комментарий удалён модератором");
  await expect(parent).not.toContainText(branch[99].text);
  await parent.getByRole("button", { name: "Ответить" }).press("Enter");
  await expect(page.getByLabel("Ваш ответ")).toBeFocused();
  expect(reads).toHaveLength(2);
});

for (const failure of ["цикл", "обрыв", "неверный родитель", "пустой ответ"]) {
  test(`контекст отклоняет неполный путь и допускает повтор по ссылке — ${failure}`, async ({ page }) => {
    const target = { ...reply, id: author.userId, parentId: reply.id, depth: 2, text: "Вложенный ответ" };
    const branch = [root, reply, target];
    let attempts = 0;
    await page.route(api, route => {
      if (new URL(route.request().url()).pathname === collection + "/context" && ++attempts === 1) {
        if (failure === "обрыв") return route.fulfill({ body: "[" + JSON.stringify(target) + "," });
        if (failure === "цикл") return route.fulfill({ json: [target, { ...reply, parentId: target.id }] });
        return route.fulfill({ json: failure === "пустой ответ" ? [] : [target, root] });
      }
      return read(route, branch);
    });
    await page.goto(path + "#comment-" + target.id);
    await expect(page.getByText("Не удалось открыть комментарий по ссылке.")).toBeVisible();
    await expect(page.getByRole("listitem")).toHaveCount(1);
    await expect(page.getByText(target.text)).toHaveCount(0);
    await page.getByLabel("Ваш комментарий").fill("Черновик");
    await page.getByRole("button", { name: "Повторить переход" }).press("Enter");
    await expect(page.locator("#comment-" + target.id)).toBeFocused();
    await expect(page.locator(".comments h2 span")).toHaveText("Загружено 3");
    await expect(page.getByLabel("Ваш комментарий")).toHaveValue("Черновик");
    expect(attempts).toBe(2);
  });
}

test("возврат гостя из кеша истории повторно открывает вложенный ответ по неизменному якорю", async ({ page }) => {
  const url = path + "#comment-" + reply.id;
  const target = page.locator("#comment-" + reply.id);
  const reads: string[] = [];
  await page.route(session, route => route.fulfill({ status: 401 }));
  await page.route(api, route => {
    const request = new URL(route.request().url());
    reads.push(request.pathname + request.search);
    return read(route, [root, reply]);
  });
  await page.goto(url);
  await expect(target).toBeFocused();
  await expect(page.getByRole("main").getByRole("link", { name: "Войти" })).toBeVisible();
  reads.length = 0;
  const restored = page.waitForResponse(response => response.url().endsWith(collection + "/page"));
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
  await restored;
  await expect(page).toHaveURL(url);
  await expect(target).toBeFocused();
  await expect(target).toBeInViewport();
  await expect(page.getByRole("button", { name: "Свернуть ответы" })).toHaveAttribute("aria-expanded", "true");
  expect(reads).toEqual([collection + "/page", collection + "/context?commentId=" + reply.id]);
});

test("после восстановления из истории можно продолжить начатый ответ за первой страницей", async ({ page }) => {
  await page.route(api, route => read(route, [root, reply]));
  await page.goto(path + "#comment-" + root.id);
  await expect(page.locator("#comment-" + root.id)).toBeFocused();
  await page.getByRole("button", { name: "Показать ответы" }).press("Enter");
  await page.locator("#comment-" + reply.id).getByRole("button", { name: "Ответить" }).press("Enter");
  await page.getByLabel("Ваш ответ").fill("Сохранить текст и адресата");
  const restored = page.waitForResponse(response => response.url().endsWith(collection + "/page"));
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
  await restored;
  await expect(page.getByLabel("Ваш ответ")).toHaveValue("Сохранить текст и адресата");
  await expect(page.getByRole("link", { name: /Ответ ·/ })).toHaveAttribute("href", "#comment-" + reply.id);
  await expect(page.getByRole("button", { name: "Отправить ответ" })).toBeEnabled();
  await expect(page.locator("#comment-" + reply.id)).toBeFocused();
});

test("незавершённая отправка при восстановлении имеет приоритет над прежним якорем", async ({ page }) => {
  const saved = Promise.withResolvers<void>();
  const created = { ...root, id: other.userId, text: "Новый комментарий" };
  const requests: string[] = [];
  await page.route(api, async route => {
    const request = route.request();
    requests.push(request.method() + " " + new URL(request.url()).pathname);
    if (request.method() === "GET") return read(route, [root, reply]);
    await saved.promise;
    return route.fulfill({ status: 201, json: created });
  });
  await page.goto(path + "#comment-" + reply.id);
  await expect(page.locator("#comment-" + reply.id)).toBeFocused();
  requests.length = 0;
  await page.getByLabel("Ваш комментарий").fill(created.text);
  await page.getByRole("button", { name: "Отправить комментарий" }).press("Enter");
  await expect.poll(() => requests).toEqual(["POST " + collection]);
  const restored = page.waitForResponse(response => response.url().endsWith(collection + "/page"));
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
  await restored;
  await expect(page.getByRole("button", { name: "Отправляем…" })).toBeDisabled();
  saved.resolve();
  await expect(page.locator("#comment-" + created.id)).toBeFocused();
  expect(requests).toEqual(["POST " + collection, "GET " + collection + "/page"]);
});

for (const status of [200, 500, 404]) {
  test(`после DELETE заглушка уточняется точечно, GET ${status} не возвращает исходный текст`, async ({ page }) => {
    const wait = Promise.withResolvers<void>();
    let deleted = false;
    const requests: string[] = [];
    await page.route(api, async route => {
      const request = route.request();
      const { pathname } = new URL(request.url());
      if (request.method() === "DELETE") {
        deleted = true;
        return route.fulfill({ status: 204 });
      }
      if (deleted) {
        requests.push(pathname);
        if (pathname === collection + "/page") return route.fulfill({ status: 404 });
        await wait.promise;
        return route.fulfill({ status, json: { ...root, status: "DeletedByModerator" } });
      }
      return read(route, [root]);
    });
    await page.goto(path);
    page.once("dialog", dialog => dialog.accept());
    await page.getByRole("button", { name: "Удалить" }).press("Enter");
    await expect(page.getByText("Комментарий удалён пользователем")).toBeVisible();
    await expect.poll(() => requests).toEqual([collection + "/" + root.id]);
    await expect(page.getByText(root.text)).toHaveCount(0);
    wait.resolve();
    if (status === 404) await expect(page.getByText("Обсуждение недоступно.")).toBeVisible();
    else if (status === 500) await expect(page.getByText(/Не удалось уточнить причину/)).toBeVisible();
    else await expect(page.getByText("Комментарий удалён модератором")).toBeVisible();
    await expect(page.getByText(root.text)).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Удалить" })).toHaveCount(0);
  });
}

test("ответ с ID из другой ветки не дублирует запись и позволяет повторить чтение", async ({ page }) => {
  const second = { ...root, id: other.userId, text: "Другая ветка" };
  let valid = false;
  await page.route(api, route => {
    if (new URL(route.request().url()).searchParams.has("parentId") && !valid) {
      return route.fulfill({ json: { items: [{ ...reply, id: second.id }], nextCursor: null } });
    }
    return read(route, [root, second, reply]);
  });
  await page.goto(path);
  await page.getByRole("button", { name: "Показать ответы" }).press("Enter");
  await expect(page.getByText("Не удалось загрузить ответы.")).toBeVisible();
  await expect(page.getByRole("listitem")).toHaveCount(2);
  valid = true;
  await page.getByRole("button", { name: "Повторить загрузку" }).press("Enter");
  await expect(page.locator("#comment-" + reply.id)).toBeFocused();
});

test("новая реплика с текстом заглушки остаётся активной, запоздалая страница не отменяет DELETE", async ({ page }) => {
  const active = { ...reply, text: "Комментарий удалён модератором" };
  const wait = Promise.withResolvers<void>();
  const writes: string[] = [];
  await page.route(api, async route => {
    const request = route.request();
    if (request.method() === "POST") {
      writes.push("POST");
      return route.fulfill({ status: 201, json: active });
    }
    if (request.method() === "DELETE") {
      writes.push("DELETE");
      return route.fulfill({ status: 204 });
    }
    if (new URL(request.url()).searchParams.has("parentId")) {
      await wait.promise;
      return read(route, [root, active]);
    }
    return read(route, [root, { ...active, status: "DeletedByAuthor" }]);
  });
  await page.goto(path);
  await page.getByRole("button", { name: "Показать ответы" }).press("Enter");
  await expect(page.getByText("Загружаем ответы…")).toBeVisible();
  await page.getByRole("button", { name: "Ответить" }).press("Enter");
  await page.getByLabel("Ваш ответ").fill(active.text);
  await page.getByRole("button", { name: "Отправить ответ" }).press("Enter");
  const row = page.locator("#comment-" + active.id);
  await expect(row).toHaveText(/Комментарий удалён модератором/);
  page.once("dialog", dialog => dialog.accept());
  await row.getByRole("button", { name: "Удалить" }).press("Enter");
  await expect(row).toContainText("Комментарий удалён пользователем");
  wait.resolve();
  await expect(page.getByText("Загружаем ответы…")).toHaveCount(0);
  await expect(row).toContainText("Комментарий удалён пользователем");
  await expect(row.getByRole("button", { name: "Удалить" })).toHaveCount(0);
  expect(writes).toEqual(["POST", "DELETE"]);
});
