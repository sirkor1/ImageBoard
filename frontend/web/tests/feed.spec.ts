import { expect, test } from "@playwright/test";
import { mockRatings } from "./mock-ratings";

test.beforeEach(mockRatings);

const path = "/feed/fresh";
const api = "**/api/feed/fresh*";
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

test("неверный курсор позволяет начать с первой страницы и увидеть пустую ленту", async ({ page }) => {
  let expired = false;
  await page.route(api, route => {
    if (new URL(route.request().url()).search) {
      expired = true;
      return route.fulfill({ status: 400 });
    }
    return route.fulfill({ json: expired ? { items: [], nextCursor: null } : { items: [b], nextCursor: cursor } });
  });
  await page.goto(path);
  await page.getByRole("button", { name: "Показать ещё" }).click();
  await expect(page.getByText(/Продолжение ленты недоступно/)).toBeVisible();
  await page.getByRole("button", { name: "Обновить ленту" }).click();
  await expect(page.getByText("Здесь пока нет постов.")).toBeVisible();
  await expect(page.getByRole("article")).toHaveCount(0);
});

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
  const button = page.getByRole("region", { name: "Публикации" }).getByRole("button");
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
  const account = page.getByRole("link", { name: "Мой аккаунт" });
  await account.focus();
  wait.resolve();
  await expect(authors).toHaveCount(1);
  await expect(account).toBeFocused();
});
