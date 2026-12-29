import { expect, test, type Page } from "@playwright/test";
import { mockRatings } from "./mock-ratings";
import { mockReaderAccess } from "./mock-moderation";

test.beforeEach(mockRatings);
test.beforeEach(mockReaderAccess);

const choices = "**/api/communities/publishable";
const posts = "**/api/posts";
const first = { id: "0576dd82-51c2-447b-a75c-0f38a3b6d413", name: "Альманах" };
const community = { id: "44bd7c17-028e-430f-ad03-3741750bafbf", name: "Книжный клуб" };
const author = { userId: "052360a7-2e6a-4a2e-8e17-dacfbce1b594", displayName: "Читатель" };
const id = "17f0ac13-e458-44bc-9702-0ae200011630";
const path = `/posts/${id}`;
const text = "<b>Что читаем?</b>\n" + "Я".repeat(500);
const post = { id, community, author, text, publishedAt: "2026-12-26T07:35:00Z" };

test.beforeEach(async ({ page }) => {
  await page.route("**/api/posts/community/*", route => route.fulfill({ json: { items: [], hasMore: false } }));
  await page.route("**/api/posts/*/comments/page*", route => route.fulfill({ json: { items: [], nextCursor: null } }));
  await page.route("**/api/identity/session", route => route.fulfill({ json: { ...author, username: "reader" } }));
});

test("теги подтверждаются Enter и запятой, удаляются до публикации", async ({ page }) => {
  await page.route(choices, route => route.fulfill({ json: [community] }));
  await page.route(posts, route => route.fulfill({ status: 201, json: { id } }));
  await page.route(`${posts}/${id}`, route => route.fulfill({ json: { ...post, tags: ["кино", "научная-фантастика"] } }));
  await page.goto("/posts/new");
  await fillPost(page);
  const input = page.getByLabel("Теги", { exact: true });
  await expect(input).toBeVisible();
  await input.fill("#КИНО");
  await input.press("Enter");
  await input.fill("лишнее,");
  await page.getByRole("button", { name: "Убрать #лишнее" }).press("Enter");
  await input.fill("кино,Научная__фантастика,");
  await expect(page.getByRole("button", { name: "Убрать #кино" })).toHaveCount(1);
  await input.fill("!");
  await input.press("Enter");
  await expect(input).toHaveAttribute("aria-invalid", "true");
  await input.fill("");
  const request = page.waitForRequest(r => r.method() === "POST" && r.url().endsWith("/api/posts"));
  await page.getByRole("button", { name: "Опубликовать" }).click();
  expect((await request).postDataJSON().tags).toEqual(["кино", "научная-фантастика"]);
  await expect(page.getByText("#научная-фантастика", { exact: true })).toBeVisible();
  await expectFits(page);
});

test("страница темы открывается по ссылке, продолжает список и восстанавливает переход", async ({ page }) => {
  const tagged = { ...post, tags: ["кино"], preview: "Первый" };
  await page.route(`${posts}/${id}`, route => route.fulfill({ json: tagged }));
  await page.route("**/api/posts/by-tag?*", route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get("tag") !== "кино") return route.fulfill({ json: { tag: "unknown", items: [], nextCursor: null } });
    return route.fulfill({ json: params.get("cursor") === "next"
      ? { tag: "кино", items: [{ ...tagged, id: first.id, preview: "Второй" }], nextCursor: null }
      : { tag: "кино", items: [tagged], nextCursor: "next" } });
  });
  await page.goto(path);
  await page.getByRole("link", { name: "#кино" }).press("Enter", { timeout: 5000 });
  await expect(page.getByRole("heading", { name: "#кино" })).toBeVisible();
  await page.getByRole("button", { name: "Показать ещё" }).press("Enter");
  await expect(page.getByText("Второй")).toBeVisible();
  await page.getByText("Первый").click();
  await expect(page).toHaveURL(path);
  await page.goBack();
  await expect(page.getByText("Второй")).toBeVisible();
  await expectFits(page);
  await page.goto("/tags/кино");
  await expect(page.getByText("Первый")).toBeVisible();
  await page.goto("/tags/unknown");
  await expect(page.getByText("Постов с этим тегом пока нет")).toBeVisible();
});

async function fillPost(page: Page) {
  await page.getByLabel("Где опубликовать").selectOption(community.id);
  await page.getByLabel("Текст поста").fill(text);
}

async function expectFits(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
}

test("из аккаунта можно выбрать сообщество, опубликовать один раз и открыть ссылки", async ({ page }) => {
  await page.route("**/api/identity/session", route => route.fulfill({ json: { ...author, username: "reader" } }));
  await page.route("**/api/users/*/profile", route => route.fulfill({ json: author }));
  await page.route(choices, route => route.fulfill({ json: [{ ...first, name: "А".repeat(100) }, community] }));
  const saved = Promise.withResolvers<void>();
  let submissions = 0;
  await page.route(posts, async route => {
    submissions++;
    expect(route.request().method()).toBe("POST");
    expect(route.request().postDataJSON()).toEqual({ communityId: community.id, text });
    await saved.promise;
    await route.fulfill({ status: 201, json: { id } });
  });
  await page.route(`${posts}/${id}`, route => route.fulfill({ json: post }));

  await page.goto("/login");
  await page.getByRole("link", { name: "Написать пост" }).click();
  await expect(page).toHaveURL("/posts/new");
  await fillPost(page);
  await expectFits(page);
  await page.getByRole("button", { name: "Опубликовать" }).dblclick();
  await expect(page.getByRole("button", { name: "Публикуем…" })).toBeDisabled();
  saved.resolve();
  await expect(page).toHaveURL(path);
  await expect(page.getByText(text)).toBeVisible();
  await page.reload();
  await expect(page.getByText(text)).toBeVisible();
  await expect(page.getByRole("link", { name: author.displayName })).toHaveAttribute("href", `/users/${author.userId}`);
  await expect(page.getByRole("link", { name: community.name })).toHaveAttribute("href", `/communities/${community.id}`);
  await expectFits(page);
  expect(submissions).toBe(1);
});

test("сообщество выбрано по ссылке, при обрыве тела 201 используется Location", async ({ page }) => {
  const url = `/communities/${community.id}`;
  await page.route(`**/api${url}`, route => route.fulfill({ json: { ...community, rules: "Правила" } }));
  await page.route(`**/api${url}/membership`, route => route.fulfill({ json: { role: "member", canPublish: true } }));
  await page.route(choices, route => route.fulfill({ json: [first, community] }));
  await page.route(posts, route => route.fulfill({ status: 201, headers: { Location: `/api${path}` }, body: "{" }));
  await page.route(`${posts}/${id}`, route => route.fulfill({ json: post }));
  await page.goto(url);
  await page.getByRole("link", { name: "Написать пост" }).press("Enter");
  await expect(page.getByRole("combobox")).toHaveValue(community.id);
  await page.getByLabel("Текст поста").fill(text);
  await page.getByRole("button", { name: "Опубликовать" }).press("Enter");
  await expect(page).toHaveURL(path);
  await expect(page.getByText(text)).toBeVisible();
});

test("гостю нужен вход, при сбое загрузки сообществ можно выбрать «Без сообщества» и повторить чтение", async ({ page }) => {
  let status = 401;
  await page.route(choices, route => route.fulfill({ status, json: [] }));
  await page.goto("/posts/new");
  await expect(page.getByRole("main").getByRole("link", { name: "Войти" })).toHaveAttribute("href", "/login");
  status = 500;
  await page.reload();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("Не удалось загрузить сообщества");
  await page.getByRole("combobox").selectOption("none");
  await page.getByLabel("Текст поста").fill(text);
  status = 200;
  await page.getByRole("button", { name: "Попробовать ещё раз" }).click();
  await expect(page.getByRole("combobox")).toHaveValue("none");
  await expect(page.getByLabel("Текст поста")).toHaveValue(text);
  await expect(page.getByRole("main").getByRole("alert")).toHaveCount(0);
});

test("публикация из профиля без сообществ доступна по ссылке и в списке автора", async ({ page }) => {
  const profile = `/users/${author.userId}`;
  const preview = "Заметка читателя";
  let published = false;
  await page.route("**/api/identity/session", route => route.fulfill({ json: { ...author, username: "reader" } }));
  await page.route(`**/api${profile}/profile`, route => route.fulfill({ json: { ...author, username: "reader", bio: null } }));
  await page.route(`${posts}/author/${author.userId}`, route => route.fulfill({
    json: { items: published ? [{ id, preview, publishedAt: post.publishedAt, community: null }] : [], hasMore: false },
  }));
  await page.route(choices, route => route.fulfill({ json: [] }));
  await page.route(posts, route => {
    expect(route.request().postDataJSON()).toEqual({ communityId: null, text: preview });
    published = true;
    return route.fulfill({ status: 201, json: { id } });
  });
  await page.route(`${posts}/${id}`, route => route.fulfill({ json: { ...post, text: preview, community: null } }));
  await page.goto(profile);
  await expect(page.getByText("Здесь пока нет постов.")).toBeVisible();
  await page.getByRole("link", { name: "Написать пост" }).click();
  await page.getByRole("combobox").selectOption({ label: "Без сообщества" });
  await expect(page.getByRole("combobox")).toHaveValue("none");
  await page.getByLabel("Текст поста").fill(preview);
  await page.getByRole("button", { name: "Опубликовать" }).click();
  await expect(page).toHaveURL(path);
  await expect(page.getByRole("heading", { name: "Пост без сообщества" })).toBeVisible();
  await expect(page.getByText(preview)).toBeVisible();
  await expect(page.locator('a[href^="/communities/"]')).toHaveCount(0);
  await page.getByRole("link", { name: author.displayName }).click();
  await expect(page.getByRole("link", { name: preview })).toHaveAttribute("href", path);
  await expectFits(page);
  published = false;
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await expect(page.getByText("Здесь пока нет постов.")).toBeVisible();
  await expect(page.getByText(preview)).toHaveCount(0);
});

test("при отказе сообщества можно явно выбрать «Без сообщества», текст сохраняется", async ({ page }) => {
  const sent: unknown[] = [];
  await page.route(choices, route => route.fulfill({ json: [community] }));
  await page.route(posts, route => {
    sent.push(route.request().postDataJSON());
    if (sent.length === 1) return route.fulfill({ status: 403 });
    return route.fulfill({ status: 201, json: { id } });
  });
  await page.route(`${posts}/${id}`, route => route.fulfill({ json: { ...post, community: null } }));
  await page.goto("/posts/new");
  await fillPost(page);
  await page.getByRole("button", { name: "Опубликовать" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("Вы больше не можете публиковать");
  await expect(page.getByRole("combobox")).toHaveValue(community.id);
  expect(sent).toEqual([{ communityId: community.id, text }]);
  await page.getByRole("combobox").selectOption("none");
  await page.getByRole("button", { name: "Опубликовать" }).click();
  await expect(page).toHaveURL(path);
  expect(sent).toEqual([{ communityId: community.id, text }, { communityId: null, text }]);
});

test("при сбое проверки сессии черновик доступен только после подтверждения того же автора", async ({ page }) => {
  let failed = false;
  await page.route("**/api/identity/session", route => failed
    ? route.fulfill({ status: 500 })
    : route.fulfill({ json: { ...author, username: "reader" } }));
  await page.route(choices, route => route.fulfill({ json: [community] }));
  await page.goto("/posts/new");
  await fillPost(page);
  failed = true;
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await expect(page.getByText("Не удалось проверить сессию.")).toBeVisible();
  await expect(page.getByLabel("Текст поста")).toHaveCount(0);
  failed = false;
  await page.getByRole("button", { name: "Проверить сессию" }).click();
  await expect(page.getByLabel("Текст поста")).toHaveValue(text);
  await expect(page.getByRole("combobox")).toHaveValue(community.id);
});

test("смена аккаунта не передаёт новому автору текст и выбор предыдущего", async ({ page }) => {
  let userId = author.userId;
  await page.route("**/api/identity/session", route => route.fulfill({ json: { userId, username: "reader" } }));
  await page.route(choices, route => route.fulfill({ json: [community] }));
  await page.goto("/posts/new");
  await fillPost(page);
  const notifySession = () => page.evaluate(() => {
    const channel = new BroadcastChannel("imageboard.account");
    channel.postMessage("session");
    channel.close();
  });
  const refreshed = page.waitForResponse(response => response.url().endsWith("/communities/publishable"));
  await notifySession();
  await refreshed;
  await expect(page.getByLabel("Текст поста")).toHaveValue(text);
  await expect(page.getByRole("combobox")).toHaveValue(community.id);

  userId = "762a74be-68ab-4ce8-9423-c82bc6c23edd";
  await notifySession();
  await expect(page.getByLabel("Текст поста")).toHaveValue("");
  await expect(page.getByRole("combobox")).toHaveValue("");
});

test("возврат к форме после выхода в другой вкладке скрывает черновик", async ({ page }) => {
  let signedIn = true;
  for (const [url, body] of [["**/api/identity/session", { ...author, username: "reader" }], [choices, [community]]] as const) {
    await page.route(url, route => signedIn ? route.fulfill({ json: body }) : route.fulfill({ status: 401 }));
  }
  await page.goto("/posts/new");
  await fillPost(page);
  signedIn = false;
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
  await expect(page.getByRole("main").getByRole("link", { name: "Войти" })).toBeVisible();
  await expect(page.getByLabel("Текст поста")).toHaveCount(0);
});

test("устаревшая ссылка не подставляет другое сообщество, невидимый текст отклоняется", async ({ page }) => {
  await page.route(choices, route => route.fulfill({ json: [community] }));
  let submissions = 0;
  await page.route(posts, route => { submissions++; return route.fulfill({ status: 400 }); });
  await page.goto(`/posts/new?communityId=${first.id}`);
  await expect(page.getByRole("combobox")).toHaveValue("");
  await expect(page.getByText(/Выберите другое/)).toBeVisible();
  await page.getByRole("combobox").selectOption(community.id);
  await page.getByLabel("Текст поста").fill(" \u200b\n");
  await page.getByRole("button", { name: "Опубликовать" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("Проверьте текст поста");
  expect(submissions).toBe(0);
});

for (const [status, message] of [
  [400, "Проверьте текст поста"],
  [401, "При отправке сессия была недействительна"],
  [403, "Вы больше не можете публиковать"],
  [500, "Не удалось подтвердить публикацию"],
  [201, "Пост опубликован, но получить ссылку"],
] as const) {
  test(`ответ ${status} без ссылки сохраняет ввод и не повторяет отправку`, async ({ page }) => {
    let submissions = 0;
    await page.route(choices, route => route.fulfill({ json: [first, community] }));
    await page.route(posts, route => {
      submissions++;
      return route.fulfill({ status, json: { id: "../bad" } });
    });
    await page.goto("/posts/new");
    await fillPost(page);
    const submit = page.getByRole("button", { name: "Опубликовать" });
    await submit.click();
    await expect(page.getByRole("main").getByRole("alert")).toContainText(message);
    await expect(page.getByLabel("Текст поста")).toHaveValue(text);
    if (status === 201) {
      await expect(submit).toHaveCount(0);
      await expect(page.getByRole("combobox")).toBeDisabled();
    }
    if (status === 403) {
      await page.getByRole("combobox").selectOption(first.id);
      await expect(submit).toBeEnabled();
    }
    expect(submissions).toBe(1);
  });
}

test("переключение вкладок сохраняет пост, ручная перезагрузка проверяет доступность", async ({ page }) => {
  let status = 500;
  await page.route(`${posts}/${id}`, route => route.fulfill({ status, json: post }));
  await page.goto(path);
  await expect(page.getByRole("main").getByRole("alert")).toContainText("Не удалось загрузить пост");
  status = 200;
  await page.getByRole("button", { name: "Попробовать ещё раз" }).click();
  await expect(page.getByText(text)).toBeVisible();
  status = 404;
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await expect(page.getByText(text)).toBeVisible();
  await page.reload();
  await expect(page.getByRole("heading", { name: "Пост недоступен" })).toBeVisible();
  await expect(page.getByText(text)).toHaveCount(0);
  await expect(page.getByText(author.displayName)).toHaveCount(0);
});

test("при восстановлении из кеша истории устаревший ответ не заменяет свежий отказ", async ({ page }) => {
  const started = Promise.withResolvers<void>();
  const finish = Promise.withResolvers<void>();
  let firstRequest = true;
  await page.route(`${posts}/${id}`, async route => {
    if (!firstRequest) return route.fulfill({ status: 404 });
    firstRequest = false;
    started.resolve();
    await finish.promise;
    await route.fulfill({ json: post });
  });
  await page.goto(path);
  await started.promise;
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
  await expect(page.getByRole("heading", { name: "Пост недоступен" })).toBeVisible();
  finish.resolve();
  await expect(page.getByText(text)).toHaveCount(0);
});

test("ответ с другим ID не показывается под запрошенным адресом", async ({ page }) => {
  await page.route(`${posts}/${id}`, route => route.fulfill({ json: { ...post, id: first.id } }));
  await page.goto(path);
  await expect(page.getByRole("main").getByRole("alert")).toContainText("Не удалось загрузить пост");
  await expect(page.getByText(text)).toHaveCount(0);
  await page.goto("/posts/bad-id");
  await expect(page.getByRole("heading", { name: "Пост недоступен" })).toBeVisible();
});

test("у гостя длинные имена и текст справа налево не обрезают дату и ссылки", async ({ page }) => {
  const name = "Ю".repeat(100);
  const displayName = "А".repeat(64);
  const story = "سلام\n\n" + "я".repeat(500);
  await page.route("**/api/identity/session", route => route.fulfill({ status: 401 }));
  await page.route(`${posts}/${id}`, route => route.fulfill({ json: {
    ...post, community: { ...community, name }, author: { ...author, displayName }, text: story,
  } }));
  await page.goto(path);
  await page.addStyleTag({ content: ":root { font-size: 150% }" });
  await expect(page.getByRole("link", { name })).toHaveAttribute("href", `/communities/${community.id}`);
  await expect(page.getByRole("link", { name: displayName })).toHaveAttribute("href", `/users/${author.userId}`);
  await expect(page.locator("time")).toHaveAttribute("datetime", post.publishedAt);
  await expect(page.locator(".post-text")).toHaveCSS("direction", "rtl");
  await expect(page.locator(".post-text")).toHaveCSS("white-space", "pre-wrap");
  expect(await page.locator(".post-text").textContent()).toBe(story);
  await expectFits(page);
});

test("в узком окне видно полное место публикации и кто прочитает запись", async ({ page }) => {
  const name = "Ю".repeat(100);
  await page.route(choices, route => route.fulfill({ json: [{ ...community, name }] }));
  await page.setViewportSize({ width: 320, height: 680 });
  await page.goto(`/posts/new?communityId=${community.id}`);
  await page.addStyleTag({ content: ":root { font-size: 200% }" });
  await expect(page.getByRole("combobox")).toHaveValue(community.id);
  const rules = page.getByRole("link", { name: /Правила сообщества/ });
  await expect(rules).toContainText(name);
  await expect(rules).toHaveAttribute("href", `/communities/${community.id}`);
  await expect(page.getByRole("combobox")).toHaveAccessibleDescription(/«Свежем»/);
  await expectFits(page);
});

test("DVP-117 неверный адрес даёт 404 и noindex без API", async ({ page }) => {
  const calls: string[] = [];
  page.on("request", r => { if (r.url().includes("/api/")) calls.push(r.method()); });
  const result = await page.goto("/posts/invalid");
  expect(result?.status()).toBe(404);
  await expect(page.locator('meta[name="robots"]').first()).toHaveAttribute("content", /noindex/);
  await expect(page.locator("h1")).toHaveText("Пост недоступен");
  expect(calls).toEqual([]);
});

for (const destination of ["none", community.id]) {
  test(`DVP-108 конфликт без сигнала очищает черновик ${destination}`, async ({ page }) => {
    let viewer = author.userId;
    const sent: (string | null)[] = [];
    await page.route("**/api/identity/session", route => route.fulfill({ json: { userId: viewer, username: "reader" } }));
    await page.route(choices, route => route.fulfill({ json: [community] }));
    await page.route(posts, async route => {
      sent.push(await route.request().headerValue("X-Expected-User-Id"));
      await route.fulfill({ status: 409, json: { code: "account_changed" } });
    });
    await page.goto("/posts/new?communityId=" + community.id);
    await page.getByRole("combobox").selectOption(destination);
    await page.getByLabel("Текст поста").fill(text);
    viewer = "762a74be-68ab-4ce8-9423-c82bc6c23edd";
    await page.getByRole("button", { name: "Опубликовать" }).press("Enter");
    await expect(page.getByLabel("Текст поста")).toHaveValue("");
    await expect(page.locator("option", { hasText: community.name })).toHaveCount(1);
    await expect(page.getByRole("combobox")).toHaveValue("");
    expect(sent).toEqual([author.userId]);
  });
}

for (const status of [200, 500]) {
  test(`DVP-120 ввод и выбор вне сообщества до ответа ${status}`, async ({ page }) => {
    const wait = Promise.withResolvers<void>();
    await page.route(choices, async route => {
      await wait.promise;
      await route.fulfill({ status, json: [community] });
    });
    await page.goto("/posts/new?communityId=" + community.id);
    const input = page.getByLabel("Текст поста");
    await expect(input).toBeEditable();
    await input.fill(text);
    await page.getByRole("combobox").selectOption("none");
    await input.focus();
    wait.resolve();
    if (status === 500) await expect(page.getByText(/Не удалось загрузить сообщества/)).toBeVisible();
    else await expect(page.locator("option", { hasText: community.name })).toHaveCount(1);
    await expect(input).toBeFocused();
    await expect(input).toHaveValue(text);
    await expect(page.getByRole("combobox")).toHaveValue("none");
  });
}

for (const status of [401, 409]) {
  test(`DVP-108 после ${status} без тела нельзя показать черновик новому пользователю`, async ({ page }) => {
    let sent = 0;
    await page.route("**/api/identity/session", route =>
      route.fulfill(sent ? { status: 401 } : { json: { ...author, username: "reader" } }));
    await page.route(choices, route => route.fulfill({ json: [community] }));
    await page.route(posts, route => {
      sent++;
      return route.fulfill({ status, body: "{" });
    });
    await page.goto("/posts/new");
    await fillPost(page);
    await page.getByRole("button", { name: "Опубликовать" }).press("Enter");
    await expect(page.getByRole("main").getByRole("link", { name: "Войти" })).toBeVisible();
    await expect(page.getByLabel("Текст поста")).toHaveCount(0);
    expect(sent).toBe(1);
  });
}

test("DVP-108 поздний 201 не открывает пост во время проверки нового владельца", async ({ page }) => {
  const wait = Promise.withResolvers<void>();
  const check = Promise.withResolvers<void>();
  let sent = 0;
  await page.route("**/api/identity/session", async route => {
    if (sent) await check.promise;
    await route.fulfill({ json: { userId: sent ? id : author.userId, username: "reader" } });
  });
  await page.route(choices, route => route.fulfill({ json: [community] }));
  await page.route(posts, async route => {
    sent++;
    await wait.promise;
    await route.fulfill({ status: 201, json: { id } });
  });
  await page.goto("/posts/new");
  await fillPost(page);
  const post = page.waitForRequest(posts);
  await page.getByRole("button", { name: "Опубликовать" }).click();
  await post;
  const session = page.waitForRequest("**/api/identity/session");
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await session;
  const response = page.waitForResponse(posts);
  wait.resolve();
  await (await response).finished();
  check.resolve();
  await page.waitForLoadState("networkidle");
  await expect(page.getByLabel("Текст поста")).toHaveValue("");
  await expect(page).toHaveURL("/posts/new");
  expect(sent).toBe(1);
});

test("DVP-108 неполная сессия не открывает редактор и список сообществ", async ({ page }) => {
  let reads = 0;
  await page.route("**/api/identity/session", route => route.fulfill({ json: { userId: author.userId } }));
  await page.route(choices, route => { reads++; return route.fulfill({ json: [community] }); });
  await page.goto("/posts/new");
  await expect(page.getByText("Не удалось проверить сессию.")).toBeVisible();
  await expect(page.getByLabel("Текст поста")).toHaveCount(0);
  expect(reads).toBe(0);
});
