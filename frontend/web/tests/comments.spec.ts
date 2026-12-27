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
  createdAt: "2026-12-26T19:20:00.000001Z",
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
  let reads = 0;
  await page.route(api, async route => {
    if (route.request().method() === "GET") {
      reads++;
      return route.fulfill({ json: items.slice(0, submitted.length) });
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
  await expect(page.locator(".comments h2 span")).toHaveText("2");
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
  await expect(page.getByRole("link", { name: "Войдите" })).toBeVisible();
  await expect(page.getByRole("textbox")).toHaveCount(0);
});

test("обрыв тела входа после смены cookie сбрасывает чужой черновик в соседней вкладке", async ({ page, context }) => {
  let writes = 0;
  await page.route(api, route => {
    if (route.request().method() === "POST") writes++;
    return route.fulfill({ json: [root] });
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
    if (route.request().method() === "GET") return route.fulfill({ json: [] });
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
      return hidden ? route.fulfill({ status }) : route.fulfill({ json: [root] });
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
      if (route.request().method() === "GET") return route.fulfill({ json: saved ? [root, reply] : [root] });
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
    if (route.request().method() === "GET") return route.fulfill({ json: writes ? [] : [root] });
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
  await expect(page.getByText("Ответ сохранён.", { exact: true })).toBeVisible();
  await expect(page.getByLabel("Ваш комментарий")).toHaveValue("");
  expect(writes).toBe(3);
});

test("локальная вставка использует точное время сервера, сохраняет строки и исключает дубли", async ({ page }) => {
  const later = { ...root, id: other.userId, createdAt: "2026-12-26T19:20:00.000002Z", text: "Позже" };
  await page.route(api, route => route.request().method() === "GET"
    ? route.fulfill({ json: [root, later] }) : route.fulfill({ status: 201, json: reply }));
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
    if (route.request().method() === "GET") return route.fulfill({ json: writes ? [root] : [] });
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
      return route.fulfill({ json: [] });
    }
    return route.fulfill({ json: state === "saved" ? [root] : [] });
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
      if (!writes) return route.fulfill({ json: [] });
      if (++refreshes === 1 || (retryFails && refreshes === 2)) return route.fulfill({ status });
      return route.fulfill({ json: [root] });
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
      if (route.request().method() === "GET") return route.fulfill({ json: writes ? [...items, created] : items });
      writes++;
      const location = variant === "API" ? `/api${path}/comments/${created.id}` : `${path}#comment-${created.id}`;
      return route.fulfill({ status: 201, headers: { Location: location }, body: "{" });
    });
    await page.goto(path);
    await page.getByRole("button", { name: "Ответить" }).first().click();
    await page.getByLabel("Ваш ответ").fill(created.text);
    await page.getByRole("button", { name: "Отправить ответ" }).click();
    const row = page.locator(`#comment-${created.id}`);
    await expect(row).toBeFocused();
    await expect(row).toBeInViewport();
    await expect(page.locator(".comments h2 span")).toHaveText("111");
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
      if (route.request().method() === "GET") return route.fulfill({ json: writes ? [root] : [] });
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
    ? route.fulfill({ json: items }) : route.fulfill({ status: 201, json: created }));
  await page.goto(`${path}#comment-${children[79].id}`);
  const last = page.locator(`#comment-${children[79].id}`);
  await expect(last).toBeFocused();
  await expect(last).toBeInViewport();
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
  await expect(row.getByRole("button", { name: "Показать ответы (80)" })).toHaveAttribute("aria-expanded", "false");
  await row.getByRole("button", { name: "Ответить" }).press("Enter");
  await page.getByLabel("Ваш ответ").fill(created.text);
  await page.getByRole("button", { name: "Отправить ответ" }).press("Enter");
  const posted = page.locator(`#comment-${created.id}`);
  await expect(posted).toBeFocused();
  await expect(posted).toBeInViewport();
  await expect(page.locator(".comments h2 span")).toHaveText("1081");
  expect(await page.locator(".comments li").count()).toBeLessThan(50);
  await posted.getByRole("link", { name: /В ответ на комментарий/ }).press("Enter");
  await expect(row).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

for (const anchor of [true, false]) {
  test(`DVP-111 возврат со входа, якорь ${anchor}`, async ({ page }) => {
    await page.route(session, route => route.fulfill({ status: 401 }));
    await page.route(api, route => route.fulfill({ json: [root, reply] }));
    await page.goto(path);
    const parent = page.locator("#comment-" + root.id);
    if (anchor) {
      const link = page.getByRole("link", { name: /В ответ на комментарий/ });
      for (let i = 0; i < 2; i++) {
        await link.press("Enter");
        await expect(parent).toBeFocused();
      }
    }
    await page.getByRole("link", { name: "Войдите", exact: true }).press("Enter");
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
      ? route.fulfill({ json: items })
      : route.fulfill({ status: 201, json: { ...reply, parentId: items[99].id } });
  });
  await page.goto(path);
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
