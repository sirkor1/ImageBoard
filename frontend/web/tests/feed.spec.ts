import { expect, test } from "@playwright/test";
import { mockRatings } from "./mock-ratings";

test.beforeEach(mockRatings);

const path = "/feed/fresh";
const api = "**/api/feed/fresh*";
const hotPath = "/feed/hot";
const hotApi = "**/api/feed/hot*";
const cursor = "first_1-page";
const author = { userId: "052360a7-2e6a-4a2e-8e17-dacfbce1b594", displayName: "Автор" };
const community = { id: "44bd7c17-028e-430f-ad03-3741750bafbf", name: "Книжный клуб" };
const a = {
  id: "00000000-0000-4000-8000-000000000002", preview: "Первая запись",
  publishedAt: "2026-01-01T10:00:00.123456Z", author, community: null,
};
const b = { ...a, id: "00000000-0000-4000-8000-000000000003", preview: "Вторая запись", community };
const c = {
  ...a, id: "00000000-0000-4000-8000-000000000001", preview: "Третья запись",
  publishedAt: "2026-01-01T10:00:00.123457Z",
};
const d = {
  ...c, id: "00000000-0000-4000-8000-000000000004", preview: "Новый пост",
  publishedAt: "2026-01-02T10:00:00Z",
};

test("переключение лент с клавиатуры сохраняет порядок сервера и разделяет продолжения", async ({ page }) => {
  await page.route(api, route => route.fulfill({ json: { items: [c, b], nextCursor: "fresh" } }));
  await page.route(hotApi, route => {
    const query = new URL(route.request().url()).search;
    if (query) expect(query).toBe("?cursor=hot");
    return route.fulfill({ json: query ? { items: [c], nextCursor: null } : { items: [a, b], nextCursor: "hot" } });
  });
  await page.route(`**/api/posts/${c.id}`, route => route.fulfill({ json: { ...c, text: c.preview } }));
  await page.route("**/api/posts/*/comments/page*", route => route.fulfill({ json: { items: [], nextCursor: null } }));
  await page.route("**/api/identity/session", route => route.fulfill({ status: 401 }));

  await page.goto(path);
  const links = page.locator('article a[href^="/posts/"]');
  const fresh = page.getByRole("link", { name: "Свежее" });
  const hot = page.getByRole("link", { name: "Горячее" });
  await expect(links).toHaveText([/Третья запись/, /Вторая запись/]);
  await expect(fresh).toHaveAttribute("aria-current", "page");
  await fresh.press("Tab");
  await expect(hot).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(hotPath);
  await expect(page.getByRole("heading", { name: "Горячее", level: 1 })).toBeVisible();
  await expect(hot).toHaveAttribute("aria-current", "page");
  await expect(fresh).not.toHaveAttribute("aria-current", "page");
  await expect(links).toHaveText([/Первая запись/, /Вторая запись/]);
  await page.getByRole("button", { name: "Показать ещё" }).press("Enter");
  await expect(links).toHaveText([/Первая запись/, /Вторая запись/, /Третья запись/]);
  await expect(links.last()).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(`/posts/${c.id}`);
  await page.goBack();
  await expect(page).toHaveURL(hotPath);
  await expect(links).toHaveCount(3);
  await expect(links.last()).toBeFocused();
  await fresh.press("Enter");
  await expect(page).toHaveURL(path);
  await expect(page.getByRole("heading", { name: "Свежее", level: 1 })).toBeVisible();
  await expect(hot).not.toHaveAttribute("aria-current", "page");
  await expect(links).toHaveText([/Третья запись/, /Вторая запись/]);
});

test("при возврате после переключения лент заново читает открытые страницы своей ленты", async ({ page }) => {
  let returning = false;
  const continuations: string[] = [];
  await page.route(hotApi, route => {
    const query = new URL(route.request().url()).search;
    if (returning && query) continuations.push(query);
    return route.fulfill({ json: query
      ? { items: [returning ? d : c], nextCursor: null }
      : { items: [a], nextCursor: returning ? "new" : "old" } });
  });
  await page.route(api, route => route.fulfill({ json: { items: [b], nextCursor: "fresh" } }));
  await page.goto(hotPath);
  const links = page.locator('article a[href^="/posts/"]');
  await page.getByRole("button", { name: "Показать ещё" }).press("Enter");
  await expect(links).toHaveText([/Первая запись/, /Третья запись/]);
  await page.getByRole("link", { name: "Свежее" }).press("Enter");
  await expect(links).toHaveText([/Вторая запись/]);
  returning = true;
  await page.goBack();
  await expect(links).toHaveText([/Первая запись/, /Новый пост/]);
  expect(continuations).toEqual(["?cursor=new"]);
});

for (const reverse of [false, true]) {
  const posts = [c, b, a].map(post => reverse ? { ...post, community: post.community ? null : community } : post);

  test(`смешанная лента и профиль ведут на одни посты, первый ${reverse ? "в сообществе" : "без сообщества"}`, async ({ page }) => {
    let inserted = false;
    await page.route(api, route => {
      const query = new URL(route.request().url()).search;
      if (query) {
        expect(query).toBe(`?cursor=${cursor}`);
        return route.fulfill({ json: { items: posts.slice(2), nextCursor: null } });
      }
      return route.fulfill({ json: { items: inserted ? [d, ...posts] : posts.slice(0, 2), nextCursor: inserted ? null : cursor } });
    });
    await page.route("**/api/identity/session", route => route.fulfill({ status: 401 }));
    await page.route(`**/api/users/${author.userId}/profile`, route => route.fulfill({
      json: { ...author, username: "reader", bio: null },
    }));
    await page.route(`**/api/posts/author/${author.userId}`, route => route.fulfill({
      json: { items: [d, ...posts], hasMore: false },
    }));
    await page.route(`**/api/posts/${a.id}`, route => route.fulfill({ json: { ...posts[2], text: a.preview } }));
    await page.route("**/api/posts/*/comments/page*", route => route.fulfill({ json: { items: [], nextCursor: null } }));

    await page.goto("/register");
    await page.getByRole("link", { name: "Свежее" }).click();
    await expect(page).toHaveURL(path);
    const links = page.locator('article a[href^="/posts/"]');
    await expect(links).toHaveText([c.preview, b.preview].map(text => text + "Открыть пост"));
    inserted = true;
    await page.getByRole("button", { name: "Показать ещё" }).press("Enter");
    await expect(links).toHaveText([c.preview, b.preview, a.preview].map(text => text + "Открыть пост"));
    await expect(links.last()).toBeFocused();
    await expect(page.getByText("Конец ленты")).toBeVisible();
    await expect(page.getByRole("button", { name: "Показать ещё" })).toHaveCount(0);
    for (const [i, post] of posts.entries()) {
      const card = page.getByRole("article").nth(i);
      await expect(links.nth(i)).toHaveAttribute("href", `/posts/${post.id}`);
      await expect(card.getByRole("link", { name: author.displayName })).toHaveAttribute("href", `/users/${author.userId}`);
      const club = card.locator('a[href^="/communities/"]');
      if (post.community) await expect(club).toHaveAttribute("href", `/communities/${community.id}`);
      else await expect(club).toHaveCount(0);
    }
    await links.last().press("Enter");
    await expect(page).toHaveURL(`/posts/${a.id}`);
    await expect(page.getByText(a.preview)).toBeVisible();
    await page.getByRole("link", { name: author.displayName }).click();
    const profile = page.getByRole("region", { name: "Посты автора" });
    for (const post of posts) {
      await expect(profile.getByRole("link", { name: post.preview })).toHaveAttribute("href", `/posts/${post.id}`);
    }
    await profile.getByRole("link", { name: a.preview }).click();
    await expect(page).toHaveURL(`/posts/${a.id}`);
    await page.getByRole("link", { name: "Свежее" }).click();
    await expect(links).toHaveText([d.preview, c.preview, b.preview, a.preview].map(text => text + "Открыть пост"));
  });

  test(`скрытый пост ${reverse ? "в сообществе" : "без сообщества"} не появляется при догрузке`, async ({ page }) => {
    let hidden = false;
    await page.route(api, route => route.fulfill({ json: new URL(route.request().url()).search
      ? { items: hidden ? [] : posts.slice(2), nextCursor: null }
      : { items: posts.slice(0, 2), nextCursor: cursor } }));
    await page.goto(path);
    await expect(page.getByRole("article")).toHaveCount(2);
    hidden = true;
    await page.getByRole("button", { name: "Показать ещё" }).press("Enter");
    await expect(page.getByText("Конец ленты")).toBeVisible();
    await expect(page.getByText("Конец ленты")).toBeFocused();
    await expect(page.getByRole("article")).toHaveCount(2);
    await expect(page.getByText(a.preview)).toHaveCount(0);
  });
}

test("невидимое имя автора не мешает чтению остальных карточек и переходу в профиль", async ({ page }) => {
  const invisible = { userId: "00000000-0000-4000-8000-000000000005", displayName: "\u200b" };
  await page.route(api, route => route.fulfill({
    json: { items: [c, { ...b, author: invisible }, a], nextCursor: null },
  }));
  await page.goto(path);
  await expect(page.locator("article a[href^='/posts/']")).toHaveText([c.preview, b.preview, a.preview].map(text => text + "Открыть пост"));
  const link = page.getByRole("article").nth(1).getByRole("link", { name: "Профиль автора" });
  await expect(link).toHaveAttribute("href", `/users/${invisible.userId}`);
  await expect(page.getByRole("link", { name: author.displayName, exact: true })).toHaveCount(2);
  await page.route("**/api/identity/session", route => route.fulfill({ status: 401 }));
  await page.route(`**/api/users/${invisible.userId}/profile`, route => route.fulfill({
    json: { ...invisible, username: "reader", bio: null },
  }));
  await page.route(`**/api/posts/author/${invisible.userId}`, route => route.fulfill({
    json: { items: [{ id: b.id, preview: b.preview, publishedAt: b.publishedAt, community }], hasMore: false },
  }));
  await link.press("Enter");
  await expect(page.getByRole("heading", { name: "Профиль автора", level: 1 })).toBeVisible();
  await expect(page.getByText("@reader")).toBeVisible();
});

for (const [label, target, destination] of [
  ["профиля", author.displayName, `/users/${author.userId}`],
  ["сообщества", community.name, `/communities/${community.id}`],
] as const) {
  test(`возврат из ${label} восстанавливает фокус на ссылке догруженной карточки`, async ({ page }) => {
    let updated = false;
    await page.route(api, route => route.fulfill({ json: new URL(route.request().url()).search
      ? { items: [b, a], nextCursor: null }
      : { items: updated ? [d] : [c], nextCursor: cursor } }));
    await page.route("**/api/identity/session", route => route.fulfill({ status: 401 }));
    await page.route(`**/api/users/${author.userId}/profile`, route => route.fulfill({
      json: { ...author, username: "reader", bio: null },
    }));
    await page.route(`**/api/posts/author/${author.userId}`, route => route.fulfill({
      json: { items: [b, a], hasMore: false },
    }));
    await page.route(`**/api/communities/${community.id}`, route => route.fulfill({
      json: { ...community, rules: "Правила" },
    }));
    await page.route(`**/api/communities/${community.id}/membership`, route => route.fulfill({ status: 401 }));
    await page.goto(path);
    await page.getByRole("button", { name: "Показать ещё" }).press("Enter");
    const link = page.getByRole("article").nth(1).getByRole("link", { name: target });
    await link.press("Enter");
    await expect(page).toHaveURL(destination);
    updated = true;
    await page.goBack();
    await expect(page.locator("article a[href^='/posts/']")).toHaveText([d.preview, b.preview, a.preview].map(text => text + "Открыть пост"));
    await expect(link).toBeFocused();
  });
}

test("назад из поста возвращает к догруженной карточке и заново проверяет видимость", async ({ page }) => {
  let hidden = false;
  await page.route(api, route => route.fulfill({ json: new URL(route.request().url()).search
    ? { items: [a], nextCursor: null }
    : { items: hidden ? [c] : [c, b], nextCursor: cursor } }));
  await page.route(`**/api/posts/${a.id}`, route => route.fulfill({ json: { ...a, text: a.preview } }));
  await page.route("**/api/posts/*/comments/page*", route => route.fulfill({ json: { items: [], nextCursor: null } }));
  await page.route("**/api/identity/session", route => route.fulfill({ status: 401 }));
  await page.goto(path);
  await page.getByRole("button", { name: "Показать ещё" }).click();
  await page.getByRole("link", { name: a.preview }).press("Enter");
  await expect(page).toHaveURL(`/posts/${a.id}`);
  hidden = true;
  await page.goBack();
  await expect(page.locator('article a[href^="/posts/"]')).toHaveText([c.preview, a.preview].map(text => text + "Открыть пост"));
  await expect(page.getByRole("link", { name: a.preview })).toBeFocused();
});

test("ошибки и повторы при догрузке сохраняют список, возврат обновляет обе страницы", async ({ page }) => {
  let attempt = 0;
  let hidden = false;
  await page.route(api, route => {
    const query = new URL(route.request().url()).search;
    if (!query) return route.fulfill({ json: { items: [c], nextCursor: hidden ? "updated" : cursor } });
    if (hidden) {
      expect(query).toBe("?cursor=updated");
      return route.fulfill({ json: { items: [a], nextCursor: null } });
    }
    expect(query).toBe(`?cursor=${cursor}`);
    attempt++;
    if (attempt === 1) return route.fulfill({ status: 500 });
    return route.fulfill({ json: { items: attempt === 2 ? [b, c] : [b, a], nextCursor: null } });
  });
  await page.goto(path);
  const links = page.locator('article a[href^="/posts/"]');
  await page.getByRole("button", { name: "Показать ещё" }).click();
  for (let i = 0; i < 2; i++) {
    await expect(page.getByText("Не удалось загрузить предыдущие посты.")).toBeVisible();
    await expect(links).toHaveText([c.preview].map(text => text + "Открыть пост"));
    await page.getByRole("button", { name: "Попробовать ещё раз" }).click();
  }
  await expect(links).toHaveText([c.preview, b.preview, a.preview].map(text => text + "Открыть пост"));
  expect(attempt).toBe(3);
  hidden = true;
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await expect(links).toHaveText([c.preview, a.preview].map(text => text + "Открыть пост"));
  await expect(page.getByText(community.name)).toHaveCount(0);
});

for (const [url, endpoint, status] of [[path, api, 400], [hotPath, hotApi, 400], [hotPath, hotApi, 410]] as const) {
  test(`${url} после ${status} сохраняет карточки и позволяет начать с первой страницы`, async ({ page }) => {
    let expired = false;
    await page.route(endpoint, route => {
      if (new URL(route.request().url()).search) {
        expired = true;
        return route.fulfill({ status });
      }
      return route.fulfill({ json: expired ? { items: [], nextCursor: null } : { items: [b], nextCursor: cursor } });
    });
    await page.goto(url);
    await page.getByRole("button", { name: "Показать ещё" }).press("Enter");
    await expect(page.getByText(/Продолжение ленты недоступно/)).toBeVisible();
    await expect(page.getByText(b.preview)).toBeVisible();
    await page.getByRole("button", { name: "Обновить ленту" }).press("Enter");
    await expect(page.getByText("Здесь пока нет постов.")).toBeVisible();
    await expect(page.getByRole("article")).toHaveCount(0);
  });
}

test("обновление после 410 запрашивает рейтинги повторно в новом порядке", async ({ page }) => {
  let expired = false;
  await page.route(hotApi, route => {
    if (new URL(route.request().url()).search) {
      expired = true;
      return route.fulfill({ status: 410 });
    }
    return route.fulfill({ json: { items: expired ? [b, a] : [a, b], nextCursor: cursor } });
  });
  const batches: string[][] = [];
  await page.route("**/api/votes/post/summary", route => {
    const ids: string[] = route.request().postDataJSON().ids;
    batches.push(ids);
    const items = ids.map(id => ({ id, score: id === a.id ? 10 : expired ? 20 : 2, choice: 0 }));
    return route.fulfill({ json: { viewerId: null, items } });
  });
  await page.goto(hotPath);
  const ratings = page.locator("article .rating");
  await expect(ratings).toHaveText(["Рейтинг 10", "Рейтинг 2"]);
  await page.getByRole("button", { name: "Показать ещё" }).press("Enter");
  await page.getByRole("button", { name: "Обновить ленту" }).press("Enter");
  await expect(ratings).toHaveText(["Рейтинг 20", "Рейтинг 10"]);
  expect(batches).toEqual([[a.id, b.id], [b.id, a.id]]);
});

test("обновление после 410 возвращает фокус и прокрутку к первому посту", async ({ page }) => {
  const items = Array.from({ length: 10 }, (_, i) => ({
    ...a, id: a.id.slice(0, -1) + i, preview: "Пост " + i,
  }));
  await page.route(hotApi, route => new URL(route.request().url()).search
    ? route.fulfill({ status: 410 })
    : route.fulfill({ json: { items, nextCursor: cursor } }));
  await page.goto(hotPath);
  const first = page.getByRole("link", { name: "Пост 0" });
  await page.getByRole("button", { name: "Показать ещё" }).click();
  const restart = page.getByRole("button", { name: "Обновить ленту" });
  await expect(restart).toBeVisible();
  await expect(first).not.toBeInViewport();
  await restart.press("Enter");
  await expect(first).toBeFocused();
  await expect(first).toBeInViewport();
});

test("«Горячее» показывает ожидание, повторяет сбой и убирает посты при запрете доступа", async ({ page }) => {
  const first = Promise.withResolvers<void>();
  let retry = false;
  await page.route(hotApi, async route => {
    if (new URL(route.request().url()).search) return route.fulfill({ status: 403 });
    await first.promise;
    return route.fulfill(retry ? { json: { items: [a], nextCursor: cursor } } : { status: 500 });
  });
  await page.goto(hotPath);
  await expect(page.getByText("Загружаем ленту…")).toBeVisible();
  first.resolve();
  await expect(page.getByText("Не удалось загрузить ленту.")).toBeVisible();
  retry = true;
  await page.getByRole("button", { name: "Попробовать ещё раз" }).press("Enter");
  await expect(page.getByText(a.preview)).toBeVisible();
  await page.getByRole("button", { name: "Показать ещё" }).press("Enter");
  await expect(page.getByText("Лента недоступна.")).toBeVisible();
  await expect(page.getByRole("article")).toHaveCount(0);
});

for (const failure of [400, 410, 500, "обрыв", 401, 403, 404] as const) {
  test(`повторное чтение «Горячего» при ошибке второй страницы — ${failure}`, async ({ page }) => {
    let updated = false;
    let retry = false;
    const queries: string[] = [];
    await page.route(hotApi, route => {
      const query = new URL(route.request().url()).search;
      if (!updated) return route.fulfill({ json: query
        ? { items: [a], nextCursor: null } : { items: [b], nextCursor: cursor } });
      queries.push(query);
      if (!query) return route.fulfill({ json: { items: [d, a], nextCursor: "updated" } });
      if (retry) return route.fulfill({ json: { items: [c], nextCursor: "more" } });
      return failure === "обрыв" ? route.abort() : route.fulfill({ status: failure });
    });
    await page.goto(hotPath);
    const more = page.getByRole("button", { name: "Показать ещё" });
    const link = page.getByRole("link", { name: a.preview });
    await more.press("Enter");
    await expect(link).toBeFocused();
    updated = true;
    const refresh = () => page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await refresh();
    if (failure === 401 || failure === 403 || failure === 404) {
      await expect(page.getByText("Лента недоступна.")).toBeVisible();
      await expect(page.getByRole("article")).toHaveCount(0);
      return;
    }

    await expect(page.getByRole("alert")).toBeVisible();
    const links = page.locator('article a[href^="/posts/"]');
    await expect(links).toHaveText([/Новый пост/, /Первая запись/]);
    await expect(link).toBeFocused();
    if (failure === 400 || failure === 410) {
      await page.getByRole("button", { name: "Обновить ленту" }).press("Enter");
      await expect(more).toBeVisible();
      expect(queries).toEqual(["", "?cursor=updated", ""]);
      return;
    }

    retry = true;
    await page.getByRole("button", { name: "Попробовать ещё раз" }).press("Enter");
    await expect(links).toHaveText([/Новый пост/, /Первая запись/, /Третья запись/]);
    await expect(links.last()).toBeFocused();
    expect(queries).toEqual(["", "?cursor=updated", "?cursor=updated"]);
    await refresh();
    await expect(more).toBeVisible();
    expect(queries.slice(3)).toEqual(["", "?cursor=updated"]);
  });
}

test("пока загружается продолжение, повторное нажатие не отправляет второй запрос", async ({ page }) => {
  const finish = Promise.withResolvers<void>();
  let requests = 0;
  await page.route(api, async route => {
    if (!new URL(route.request().url()).search) {
      return route.fulfill({ json: { items: [c], nextCursor: cursor } });
    }
    requests++;
    await finish.promise;
    await route.fulfill({ json: { items: [a], nextCursor: null } });
  });
  await page.goto(path);
  const button = page.getByRole("region", { name: "Публикации" })
    .getByRole("button", { name: /Показать ещё|Загружаем…/ });
  await button.press("Enter");
  await expect(button).toBeDisabled();
  await page.keyboard.press("Enter");
  finish.resolve();
  await expect(page.getByText("Конец ленты")).toBeVisible();
  expect(requests).toBe(1);
});

test("повреждённая карточка, повтор и запрет доступа не раскрывают содержимое", async ({ page }) => {
  const long = { ...a, preview: "я".repeat(160), community: { ...community, name: "ю".repeat(100) } };
  let valid = false;
  let denied = false;
  await page.route(api, route => route.fulfill({
    status: denied ? 403 : 200,
    json: { items: valid ? [long] : [{ ...b, community: { name: community.name } }], nextCursor: null },
  }));
  await page.goto(path);
  await expect(page.getByText("Не удалось загрузить ленту.")).toBeVisible();
  await expect(page.getByText(b.preview)).toHaveCount(0);
  valid = true;
  await page.getByRole("button", { name: "Попробовать ещё раз" }).click();
  await expect(page.getByText(long.preview)).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  denied = true;
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })));
  await expect(page.getByText("Лента недоступна.")).toBeVisible();
  await expect(page.getByText(long.preview)).toHaveCount(0);
});

test("пустое начало сохраняет действие, переносы и длинные имена помещаются при увеличении", async ({ page }) => {
  await page.route("**/api/identity/session", route => route.fulfill({ status: 401 }));
  await page.route(api, route => route.fulfill({ json: {
    items: [{ ...b, preview: " \n\u200b ", author: { ...author, displayName: "я".repeat(64) } },
      { ...a, preview: "Первая  строка\nВторая строка" }],
    nextCursor: null,
  } }));
  await page.goto(path);
  await page.addStyleTag({ content: ":root { font-size: 150% }" });
  const first = page.getByRole("article").first();
  await expect(first.getByRole("link", { name: "Открыть пост", exact: true })).toHaveAttribute("href", `/posts/${b.id}`);
  await expect(page.getByText("Первая строка Вторая строка")).toHaveCSS("white-space", "pre-wrap");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.getByRole("link", { name: "Написать пост" }).press("Enter");
  await expect(page).toHaveURL("/posts/new");
});

test("DVP-115 возврат в ленту различает ссылки автора и учитывает ручной перенос фокуса", async ({ page }) => {
  let items = [b, a];
  let wait = Promise.withResolvers<void>();
  wait.resolve();
  await page.route(api, async route => {
    await wait.promise;
    await route.fulfill({ json: { items, nextCursor: null } });
  });
  await page.goto(path);
  const authors = page.getByRole("link", { name: author.displayName, exact: true });
  const refresh = () => page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await authors.nth(1).focus();
  await refresh();
  await expect(authors.nth(1)).toBeFocused();
  items = [b];
  await refresh();
  await expect(authors).toHaveCount(1);
  await expect(page.getByRole("region", { name: "Публикации" })).toBeFocused();
  wait = Promise.withResolvers<void>();
  await authors.first().focus();
  await refresh();
  const account = page.getByRole("banner").getByRole("link", { name: "Войти" });
  await account.focus();
  wait.resolve();
  await expect(authors).toHaveCount(1);
  await expect(account).toBeFocused();
});
