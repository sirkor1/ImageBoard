import { expect, test } from "@playwright/test";
import { mockRatings } from "./mock-ratings";
import { mockReaderAccess } from "./mock-moderation";

test.beforeEach(mockRatings);
test.beforeEach(mockReaderAccess);

const userId = "052360a7-2e6a-4a2e-8e17-dacfbce1b594";
const profilePath = `/users/${userId}`;
const profileApi = `**/api/users/${userId}/profile`;
const sessionApi = "**/api/identity/session";
const user = { userId, username: "test_reader" };
const visitor = { userId: "762a74be-68ab-4ce8-9423-c82bc6c23edd", username: "visitor" };
const profile = { ...user, displayName: "Читатель", bio: "Заметки о книгах" };

test.beforeEach(async ({ page }) => {
  await page.route(`**/api/posts/author/${userId}`, route => route.fulfill({ json: { items: [], hasMore: false } }));
});

test("смена сессии в соседней вкладке удаляет черновик даже при возврате владельца", async ({ page, context }) => {
  let viewer: typeof user | null = user;
  const other = await context.newPage();
  await other.goto("/register");
  await page.route(sessionApi, route => route.fulfill(viewer ? { json: viewer } : { status: 401 }));
  await page.route(profileApi, route => {
    expect(route.request().method()).toBe("GET");
    return route.fulfill({ json: profile });
  });
  await page.goto(profilePath);
  const bio = page.getByLabel("О себе");
  const name = page.getByLabel("Отображаемое имя");
  const compose = page.getByRole("link", { name: "Написать пост" });
  async function changeSession(next: typeof viewer) {
    viewer = next;
    const read = page.waitForResponse(sessionApi, { timeout: 5000 });
    await other.evaluate(() => {
      const channel = new BroadcastChannel("imageboard.account");
      channel.postMessage("session");
      channel.close();
    });
    await read;
  }
  for (const next of [visitor, null]) {
    await name.fill("Личное имя");
    await bio.fill("Мои заметки");
    await changeSession(next);
    await expect(page.locator("form.profile-editor")).toHaveCount(0);
    await expect(compose).toHaveCount(0);
    await expect(page.getByText(profile.bio)).toBeVisible();
    await changeSession(user);
    await expect(name).toHaveValue(profile.displayName);
    await expect(bio).toHaveValue(profile.bio);
    await expect(compose).toBeVisible();
  }
});

test("проверка сессии скрывает правки до успешного повтора того же владельца", async ({ page }) => {
  const wait = Promise.withResolvers<void>();
  let failed = false;
  await page.route(sessionApi, async route => {
    if (!failed) return route.fulfill({ json: user });
    await wait.promise;
    await route.fulfill({ status: 500 });
  });
  await page.route(profileApi, route => {
    expect(route.request().method()).toBe("GET");
    return route.fulfill({ json: profile });
  });
  await page.goto(profilePath);
  const bio = page.getByLabel("О себе");
  const name = page.getByLabel("Отображаемое имя");
  await name.fill("Изменённое имя");
  await bio.fill("Черновик");
  failed = true;
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await expect(page.locator("form.profile-editor")).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Написать пост" })).toHaveCount(0);
  await expect(page.getByText(profile.bio)).toBeVisible();
  wait.resolve();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("проверить сессию");
  await expect(bio).toHaveCount(0);
  failed = false;
  await page.getByRole("button", { name: "Проверить сессию ещё раз" }).press("Enter");
  await expect(bio).toHaveValue("Черновик");
  await expect(name).toHaveValue("Изменённое имя");
});

for (const status of [401, 403]) {
  test(`после ${status} редактор перепроверяет права и не повторяет PUT`, async ({ page }) => {
    let saves = 0;
    await page.route(sessionApi, route => {
      if (!saves) return route.fulfill({ json: user });
      return route.fulfill(status === 401 ? { status } : { json: visitor });
    });
    await page.route(profileApi, route => {
      if (route.request().method() !== "PUT") return route.fulfill({ json: profile });
      saves++;
      return route.fulfill({ status });
    });
    await page.goto(profilePath);
    await page.getByLabel("О себе").fill("Личное");
    await page.getByRole("button", { name: "Сохранить профиль" }).press("Enter");
    await expect(page.getByLabel("О себе")).toHaveCount(0);
    await expect(page.getByText(profile.bio)).toBeVisible();
    await expect(page.getByRole("link", { name: "Написать пост" })).toHaveCount(0);
    expect(saves).toBe(1);
  });
}

test("запоздалый PUT прежнего владельца не меняет профиль после смены сессии", async ({ page }) => {
  let viewer = user;
  const held = Promise.withResolvers<void>();
  await page.route(sessionApi, route => route.fulfill({ json: viewer }));
  await page.route(profileApi, async route => {
    if (route.request().method() !== "PUT") return route.fulfill({ json: profile });
    await held.promise;
    await route.fulfill({ json: { ...profile, bio: "Запоздалый ответ" } });
  });
  await page.goto(profilePath);
  await page.getByLabel("О себе").fill("Черновик");
  const submitted = page.waitForRequest(request => request.method() === "PUT");
  await page.getByRole("button", { name: "Сохранить профиль" }).press("Enter");
  await submitted;
  viewer = visitor;
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await expect(page.getByLabel("О себе")).toHaveCount(0);
  const response = page.waitForResponse(result => result.request().method() === "PUT");
  held.resolve();
  await (await response).finished();
  await expect(page.getByText(profile.bio)).toBeVisible();
  await expect(page.getByLabel("О себе")).toHaveCount(0);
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
  await expect(page.getByRole("heading", { name: "Автор", exact: true })).toBeVisible();
  await expect(page.getByRole("paragraph").filter({ hasText: "Новое описание" })).toBeVisible();
  await page.goto("/login");
  await expect(page.getByRole("link", { name: "Автор" })).toHaveAttribute("href", profilePath);
});

for (const authenticated of [false, true]) {
  test(authenticated ? "другой пользователь видит публичный профиль" : "гость видит публичный профиль", async ({ page }) => {
    await page.route(sessionApi, (route) => authenticated
      ? route.fulfill({ json: visitor })
      : route.fulfill({ status: 401 }));
    await page.route(profileApi, (route) => route.fulfill({ json: profile }));

    const session = page.waitForResponse((response) => response.url().endsWith("/api/identity/session"));
    await page.goto(profilePath);
    await session;
    await expect(page.getByRole("heading", { name: profile.displayName })).toBeVisible();
    await expect(page.getByText(profile.bio)).toBeVisible();
    await expect(page.getByRole("button", { name: "Сохранить профиль" })).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Написать пост" })).toHaveCount(0);
  });
}

test("ошибка списка не скрывает профиль, гость может повторить чтение постов автора", async ({ page }) => {
  const postId = "17f0ac13-e458-44bc-9702-0ae200011630";
  await page.route(sessionApi, route => route.fulfill({ status: 401 }));
  await page.route(profileApi, route => route.fulfill({ json: profile }));
  let failed = true;
  await page.route(`**/api/posts/author/${userId}`, route => failed
    ? route.fulfill({ status: 500 })
    : route.fulfill({ json: {
        items: [{ id: postId, preview: "Моя заметка", publishedAt: "2026-12-26T08:00:00Z", community: null }],
        hasMore: false,
      } }));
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

const community = { id: "44bd7c17-028e-430f-ad03-3741750bafbf", name: "Книжный клуб" };
const newer = {
  id: "33fd404d-094d-4432-987c-334963775d27", preview: "Планы на январь",
  publishedAt: "2026-12-26T08:00:00.123456+00:00", community: null,
};
const older = {
  id: "17f0ac13-e458-44bc-9702-0ae200011630", preview: "Что читаем в январе?",
  publishedAt: "2026-12-26T07:35:00Z", community,
};

for (const viewer of ["автор", "другой пользователь", "гость"]) {
  test(`${viewer} видит оба поста один раз и переходит к тому же посту из сообщества`, async ({ page }) => {
    await page.route(sessionApi, route => viewer === "гость"
      ? route.fulfill({ status: 401 })
      : route.fulfill({ json: viewer === "автор" ? user : visitor }));
    await page.route(profileApi, route => route.fulfill({ json: profile }));
    let hidden = false;
    await page.route(`**/api/posts/author/${userId}`, route => route.fulfill({
      json: { items: hidden ? [newer] : [newer, older], hasMore: false },
    }));
    await page.route("**/api/posts/*/comments/page*", route => route.fulfill({ json: { items: [], nextCursor: null } }));
    await page.route(`**/api/posts/${older.id}`, route => route.fulfill({
      json: { id: older.id, publishedAt: older.publishedAt, author: profile, community, text: older.preview },
    }));

    await page.goto(profilePath);
    const list = page.getByRole("region", { name: "Посты автора" });
    const postLinks = list.locator('a[href^="/posts/"]');
    await expect(postLinks).toHaveText([newer.preview, older.preview].map(text => text + "Открыть пост"));
    await expect(postLinks.first()).toHaveAttribute("href", `/posts/${newer.id}`);
    await expect(list.getByRole("link", { name: community.name })).toHaveAttribute("href", `/communities/${community.id}`);
    await expect(page.getByRole("link", { name: "Написать пост" })).toHaveCount(viewer === "автор" ? 1 : 0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await postLinks.last().press("Enter");
    await expect(page).toHaveURL(`/posts/${older.id}`);
    await expect(page.getByText(older.preview)).toBeVisible();
    await page.getByRole("link", { name: profile.displayName }).click();
    await expect(postLinks).toHaveCount(2);
    hidden = true;
    await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await expect(postLinks).toHaveText([newer.preview].map(text => text + "Открыть пост"));
    await expect(list.getByText(community.name)).toHaveCount(0);
  });
}

test("продолжение списка сохраняет точное время, переживает ошибку и не повторяет посты", async ({ page }) => {
  await page.route(sessionApi, route => route.fulfill({ status: 401 }));
  await page.route(profileApi, route => route.fulfill({ json: profile }));
  let attempts = 0;
  await page.route(`**/api/posts/author/${userId}*`, route => {
    const query = new URL(route.request().url()).searchParams;
    if (!query.size) return route.fulfill({ json: { items: [newer], hasMore: true } });
    expect(query.get("beforePublishedAt")).toBe(newer.publishedAt);
    expect(query.get("beforeId")).toBe(newer.id);
    attempts++;
    if (attempts === 1) return route.fulfill({ status: 500 });
    return route.fulfill({ json: { items: [older], hasMore: false } });
  });

  await page.goto(profilePath);
  const links = page.locator('ol a[href^="/posts/"]');
  await page.getByRole("button", { name: "Показать ещё" }).press("Enter");
  await expect(page.getByText("Не удалось загрузить предыдущие посты.")).toBeVisible();
  await expect(links).toHaveText([newer.preview].map(text => text + "Открыть пост"));
  await page.getByRole("button", { name: "Попробовать ещё раз" }).press("Enter");
  await expect(links).toHaveText([newer.preview, older.preview].map(text => text + "Открыть пост"));
  await expect(links.last()).toBeFocused();
  await expect(page.getByRole("button", { name: "Показать ещё" })).toHaveCount(0);
  expect(attempts).toBe(2);
});

test("пустая последняя страница в профиле переводит фокус на конец списка", async ({ page }) => {
  await page.route(sessionApi, route => route.fulfill({ status: 401 }));
  await page.route(profileApi, route => route.fulfill({ json: profile }));
  await page.route(`**/api/posts/author/${userId}*`, route => route.fulfill({
    json: new URL(route.request().url()).searchParams.has("beforeId")
      ? { items: [], hasMore: false }
      : { items: [newer], hasMore: true },
  }));
  await page.goto(profilePath);
  const list = page.getByRole("region", { name: "Посты автора" });
  await list.getByRole("button", { name: "Показать ещё" }).press("Enter");
  await expect(list.getByRole("status")).toHaveText("Конец списка");
  await expect(list.getByRole("status")).toBeFocused();
  await expect(list.getByRole("link", { name: newer.preview })).toBeVisible();
});

test("возврат в профиль проверяет видимость догруженных записей и сохраняет глубину списка", async ({ page }) => {
  await page.route(sessionApi, route => route.fulfill({ status: 401 }));
  await page.route(profileApi, route => route.fulfill({ json: profile }));
  let hidden = false;
  const last = { ...older, id: "14a65f61-695d-46b2-a0db-b9adb7c79ec6", preview: "Архив" };
  await page.route(`**/api/posts/author/${userId}*`, route => {
    const query = new URL(route.request().url()).searchParams;
    return route.fulfill({ json: query.has("beforeId")
      ? { items: hidden ? [last] : [older, last], hasMore: false }
      : { items: [newer], hasMore: true } });
  });
  await page.goto(profilePath);
  const posts = page.locator('ol a[href^="/posts/"]');
  await page.getByRole("button", { name: "Показать ещё" }).click();
  await expect(posts).toHaveText([newer.preview, older.preview, last.preview].map(text => text + "Открыть пост"));
  hidden = true;
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await expect(posts).toHaveText([newer.preview, last.preview].map(text => text + "Открыть пост"));
  await expect(page.getByRole("button", { name: "Показать ещё" })).toHaveCount(0);
});

test("пост с невидимым началом текста остаётся доступен по ссылке", async ({ page }) => {
  await page.route(sessionApi, route => route.fulfill({ status: 401 }));
  await page.route(profileApi, route => route.fulfill({ json: profile }));
  await page.route(`**/api/posts/author/${userId}`, route => route.fulfill({
    json: { items: [{ ...newer, preview: "\u200b".repeat(160) }], hasMore: false },
  }));
  await page.goto(profilePath);
  await expect(page.getByRole("link", { name: "Открыть пост" })).toHaveAttribute("href", `/posts/${newer.id}`);
});

test("неполное сообщество не превращает запись в публикацию без сообщества", async ({ page }) => {
  await page.route(sessionApi, route => route.fulfill({ status: 401 }));
  await page.route(profileApi, route => route.fulfill({ json: profile }));
  await page.route(`**/api/posts/author/${userId}`, route => route.fulfill({
    json: { items: [{ ...older, community: { name: community.name } }], hasMore: false },
  }));
  await page.goto(profilePath);
  await expect(page.getByText("Не удалось загрузить посты.")).toBeVisible();
  await expect(page.getByText(older.preview)).toHaveCount(0);
});

test("после ошибок 400, 401 и 500 владелец может сохранить прежний черновик", async ({ page }) => {
  let saves = 0;
  await page.route(sessionApi, route => route.fulfill({ json: user }));
  await page.route(profileApi, route => {
    if (route.request().method() !== "PUT") return route.fulfill({ json: profile });
    const status = [400, 401, 500, 200][saves++];
    return route.fulfill({ status, json: { ...profile, bio: "Обновление" } });
  });
  await page.goto(profilePath);
  const input = page.getByLabel("О себе");
  const save = page.getByRole("button", { name: "Сохранить профиль" });
  await input.fill("Обновление");
  for (const reason of ["Проверьте", "Сессия истекла", "Не удалось сохранить"]) {
    await save.press("Enter");
    await expect(page.getByRole("main").getByRole("alert")).toContainText(reason);
    await expect(input).toHaveValue("Обновление");
    await expect(page.getByText(profile.bio)).toBeVisible();
  }
  await save.press("Enter");
  await expect(page.getByText("Профиль сохранён.")).toBeVisible();
  await expect(page.locator("p.reading-text")).toHaveText("Обновление");
  expect(saves).toBe(4);
});

test("DVP-116 неверный профиль можно перечитать, чужие записи не запрашиваются", async ({ page }) => {
  const responses = [{ ...profile, userId: visitor.userId }, { ...profile, bio: 10 }, user, null,
    { ...profile, userId: userId.toUpperCase(), bio: null, displayName: "\u200B" }];
  let current = 0;
  let foreign = 0;
  await page.route(sessionApi, route => route.fulfill({ json: user }));
  await page.route("**/api/posts/author/" + visitor.userId, route => { foreign++; return route.abort(); });
  await page.route(profileApi, route => route.fulfill(responses[current] ? { json: responses[current] } : { body: "{" }));
  await page.goto(profilePath);
  while (current < responses.length - 1) {
    await expect(page.getByText("Не удалось загрузить профиль.")).toBeVisible();
    await expect(page.getByLabel("О себе")).toHaveCount(0);
    current++;
    const response = page.waitForResponse(profileApi);
    await page.getByRole("button", { name: "Попробовать ещё раз" }).press("Enter");
    await response;
  }
  await expect(page.locator("h1")).toHaveText("Профиль автора");
  await expect(page.getByLabel("О себе")).toHaveValue("");
  expect(foreign).toBe(0);
});

test("DVP-116 чужой результат PUT сохраняет правки без второй записи", async ({ page }) => {
  let saves = 0;
  await page.route(sessionApi, route => route.fulfill({ json: user }));
  await page.route(profileApi, route => {
    if (route.request().method() === "GET") return route.fulfill({ json: profile });
    saves++;
    return route.fulfill({ json: { ...profile, ...visitor } });
  });
  await page.goto(profilePath);
  await page.getByLabel("О себе").fill("Новое");
  await page.getByRole("button", { name: "Сохранить профиль" }).press("Enter");
  await expect(page.getByRole("main").getByRole("alert")).toBeVisible();
  await expect(page.getByLabel("О себе")).toHaveValue("Новое");
  await expect(page.getByText(profile.bio)).toBeVisible();
  expect(saves).toBe(1);
});

test("DVP-115 возвращает фокус на сообщество в профиле", async ({ page }) => {
  await page.route(sessionApi, route => route.fulfill({ status: 401 }));
  await page.route(profileApi, route => route.fulfill({ json: profile }));
  const requests: string[] = [];
  await page.route(`**/api/posts/author/${userId}*`, route => {
    const query = new URL(route.request().url()).search;
    requests.push(query);
    return route.fulfill({ json: { items: query ? [older] : [newer], hasMore: !query } });
  });
  await page.goto(profilePath);
  await page.getByRole("button", { name: "Показать ещё" }).press("Enter");
  const target = page.getByRole("link", { name: community.name });
  await target.focus();
  const cursor = requests.at(-1);
  expect(cursor).toContain(encodeURIComponent(newer.publishedAt));
  requests.length = 0;
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await expect(target).toBeFocused();
  await expect(page).toHaveURL(profilePath);
  expect(requests).toEqual(["", cursor]);
});

test("DVP-118 чтение сессии и постов не ждёт подтверждения профиля", async ({ page }) => {
  const wait = Promise.withResolvers<void>();
  await page.route(sessionApi, route => route.fulfill({ json: user }));
  await page.route(profileApi, async route => {
    await wait.promise;
    await route.fulfill({ json: profile });
  });
  const url = `**/api/posts/author/${userId}`;
  await page.route(url, route => route.fulfill({ json: { items: [newer], hasMore: false } }));
  const started = Promise.all([sessionApi, url].map(pattern => page.waitForResponse(pattern, { timeout: 5000 })));
  await page.goto(profilePath);
  await started;
  await expect(page.getByText(newer.preview)).toHaveCount(0);
  wait.resolve();
  await expect(page.getByText(newer.preview)).toBeVisible();
  await expect(page.getByLabel("О себе")).toBeVisible();
});

test("DVP-106 после перепроверки того же автора успешный PUT обновляет профиль", async ({ page }) => {
  const hold = Promise.withResolvers<void>();
  let writes = 0;
  await page.route(sessionApi, route => route.fulfill({ json: user }));
  await page.route(profileApi, async route => {
    if (route.request().method() === "GET") return route.fulfill({ json: profile });
    writes++;
    await hold.promise;
    await route.fulfill({ json: { ...profile, displayName: "Сохранённое имя" } });
  });
  await page.goto(profilePath);
  await page.getByLabel("Отображаемое имя").fill("Сохранённое имя");
  const post = page.waitForRequest(req => req.method() === "PUT");
  await page.getByRole("button", { name: "Сохранить профиль" }).click();
  await post;
  const session = page.waitForResponse(sessionApi);
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await session;
  await expect(page.getByLabel("О себе")).toHaveValue(profile.bio);
  hold.resolve();
  await expect(page.getByRole("heading", { name: "Сохранённое имя" })).toBeVisible();
  await expect(page.getByText("Профиль сохранён.")).toBeVisible();
  expect(writes).toBe(1);
});
