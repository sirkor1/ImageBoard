import { expect, test, type Page } from "@playwright/test";
import { mockRatings } from "./mock-ratings";

const uuid = (id: number) => `30000000-0000-4000-8000-${String(id).padStart(12, "0")}`;
const user = { userId: uuid(1), username: "reader" };
const other = { userId: uuid(2), username: "second" };
const author = { ...other, displayName: "Автор" };
const createdAt = "2026-12-27T18:00:00Z";
const post = { id: uuid(3), author, text: "Дорога к реке", publishedAt: createdAt, community: null };
const path = "/posts/" + post.id;
const comment = {
  id: uuid(4), author, text: "Где мост?", createdAt, parentId: null, depth: 0,
  status: "Active", canReply: true, hasReplies: false,
};
const report = {
  id: uuid(5), targetType: "post", targetId: post.id, postId: post.id, reason: "spam", status: "pending", createdAt,
};
const reply = { ...report, id: uuid(6), targetType: "comment", targetId: comment.id, reason: "abuse" };
const session = "**/api/identity/session";
const access = "**/api/moderation/access";
const reports = "**/api/moderation/reports";

test.beforeEach(mockRatings);
test.beforeEach(async ({ page }) => {
  await page.route(session, route => route.fulfill({ json: user }));
  await page.route("**/api/users/*/profile", route => route.fulfill({ status: 404 }));
  await page.route("**/api" + path, route => route.fulfill({ json: post }));
  await page.route("**/api" + path + "/comments/page", route => route.fulfill({ json: {
    items: [comment, { ...comment, id: uuid(7), status: "DeletedByAuthor" },
      { ...comment, id: uuid(8), status: "DeletedByModerator" }],
    nextCursor: null,
  } }));
});

async function openForm(page: Page, target = "пост") {
  const trigger = page.getByRole("button", { name: "Пожаловаться на " + target });
  await expect(trigger).toBeVisible();
  await trigger.press("Enter");
  const dialog = page.getByRole("dialog", { name: "Жалоба на " + target });
  const reason = dialog.getByRole("combobox", { name: "Причина жалобы" });
  await expect(reason).toBeFocused();
  return { trigger, dialog, reason, submit: dialog.getByRole("button", { name: "Отправить жалобу" }) };
}

test("жалоба с клавиатуры не скрывает пост, повтор возвращает первый номер и сохраняет причину", async ({ page }) => {
  const sent: unknown[] = [];
  const wait = Promise.withResolvers<void>();
  await page.route(reports, async route => {
    const request = route.request();
    expect(request.method()).toBe("POST");
    expect(await request.headerValue("x-expected-user-id")).toBe(user.userId);
    sent.push(request.postDataJSON());
    await wait.promise;
    await route.fulfill({ status: sent.length === 1 ? 201 : 200, json: { id: report.id } });
  });
  await page.goto(path);
  const { trigger, dialog, reason, submit } = await openForm(page);
  await expect(reason).toHaveValue("");
  await expect(reason.locator("option").filter({ hasNotText: /Выбери/ }))
    .toHaveText(["Спам", "Оскорбления", "Опасный контент", "Другое"]);
  await submit.press("Enter");
  await expect(reason).toBeFocused();
  await reason.press("ArrowDown");
  await page.keyboard.press("Tab");
  await expect(submit).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(dialog.getByRole("button", { name: /Отправляем/ })).toBeDisabled();
  wait.resolve();
  const receipt = dialog.getByRole("status");
  await expect(receipt).toContainText("Жалоба отправлена");
  await expect(receipt).toContainText(report.id);
  await dialog.getByRole("button", { name: "Закрыть" }).press("Enter");
  await expect(trigger).toBeFocused();
  await expect(page.getByText(post.text)).toBeVisible();
  await trigger.press("Space");
  await reason.selectOption({ label: "Другое" });
  await submit.press("Enter");
  await expect(receipt).toContainText("Жалоба уже отправлена");
  await expect(receipt).toContainText("первая причина");
  await expect(receipt).toContainText(report.id);
  await page.keyboard.press("Escape");
  await expect(trigger).toBeFocused();
  expect(sent).toEqual([
    { targetType: "post", targetId: post.id, reason: "spam" },
    { targetType: "post", targetId: post.id, reason: "other" },
  ]);
});

test("у удалённых реплик нет действия, обрыв оставляет причину, отказ закрывает отправку", async ({ page }) => {
  let writes = 0;
  await page.route(reports, route => {
    expect(route.request().postDataJSON()).toEqual({ targetType: "comment", targetId: comment.id, reason: "danger" });
    return ++writes === 1 ? route.abort() : route.fulfill({ status: 404 });
  });
  await page.goto(path);
  await expect(page.getByRole("listitem")).toHaveCount(3);
  const { dialog, reason, submit } = await openForm(page, "комментарий");
  await reason.selectOption({ label: "Опасный контент" });
  await submit.press("Space");
  await expect(dialog.getByRole("alert")).toContainText("Не удалось подтвердить");
  await expect(reason).toHaveValue("danger");
  await submit.press("Enter");
  await expect(dialog.getByRole("alert")).toContainText("недоступен");
  await expect(submit).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(page.getByText(comment.text)).toBeVisible();
  expect(writes).toBe(2);
});

for (const status of [401, 409]) {
  test(`пропуск смены сессии, ${status} скрывает форму без повторной жалобы`, async ({ page }) => {
    let writes = 0;
    await page.route(session, route => route.fulfill(writes
      ? status === 401 ? { status: 401 } : { json: other } : { json: user }));
    await page.route(reports, async route => {
      expect(await route.request().headerValue("x-expected-user-id")).toBe(user.userId);
      writes++;
      await route.fulfill({ status });
    });
    await page.goto(path);
    const { reason, submit, dialog } = await openForm(page);
    await reason.selectOption("spam");
    await submit.click();
    await expect(dialog).toHaveCount(0);
    await expect(page.getByRole("main").getByRole("alert")).toContainText(status === 409 ? "Аккаунт изменился" : "Сессия завершена");
    if (status === 409) {
      await expect((await openForm(page)).reason).toHaveValue("");
    } else {
      await expect(page.getByRole("link", { name: "Войдите" })).toBeVisible();
      await expect(page.getByRole("button", { name: /Пожаловаться/ })).toHaveCount(0);
    }
    expect(writes).toBe(1);
  });
}

for (const submitted of [false, true]) {
  test(`при пропущенном сигнале о смене аккаунта скрывается ${submitted ? "номер жалобы" : "причина"}`, async ({ page }) => {
    let writes = 0;
    await page.route(reports, route => {
      writes++;
      return route.fulfill({ status: 201, json: { id: report.id } });
    });
    await page.goto(path);
    const { dialog, reason, submit } = await openForm(page);
    await reason.selectOption("spam");
    const receipt = dialog.getByRole("status").filter({ hasText: report.id });
    if (submitted) {
      await submit.click();
      await expect(receipt).toBeVisible();
    }

    const verification = Promise.withResolvers<void>();
    await page.route(session, async route => {
      await verification.promise;
      await route.fulfill({ json: user });
    });
    const returnToTab = () => page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await returnToTab();
    await expect(submitted ? receipt : reason).not.toBeVisible();
    verification.resolve();
    if (submitted) await expect(receipt).toBeVisible();
    else await expect(reason).toHaveValue("spam");

    await page.route(session, route => route.fulfill({ json: other }));
    await returnToTab();
    await expect(page.locator("dialog.report-dialog")).toHaveCount(0);
    await expect((await openForm(page)).reason).toHaveValue("");
    expect(writes).toBe(submitted ? 1 : 0);
  });

  test(`после выхода в другой вкладке исчезают очередь и ${submitted ? "номер жалобы" : "выбор причины"}`, async ({ page, context }) => {
    let signedIn = true;
    const queue = await context.newPage();
    const account = await context.newPage();
    for (const tab of [page, queue, account]) {
      await tab.route(session, route => {
        if (route.request().method() === "DELETE") {
          signedIn = false;
          return route.fulfill({ status: 204 });
        }
        return route.fulfill(signedIn ? { json: user } : { status: 401 });
      });
    }
    await account.route("**/api/users/*/profile", route => route.fulfill({ status: 404 }));
    await account.route(access, route => route.fulfill({ json: { canModerate: true } }));
    await queue.route(reports, route => route.fulfill({ json: { items: [report], nextCursor: null } }));
    await page.route(reports, route => route.fulfill({ status: 201, json: { id: report.id } }));
    await page.goto(path);
    const { dialog, reason, submit } = await openForm(page, "комментарий");
    await reason.selectOption("abuse");
    if (submitted) {
      await submit.click();
      await expect(dialog.getByRole("status")).toContainText(report.id);
    }
    await queue.goto("/moderation");
    await expect(queue.getByRole("listitem")).toContainText("Спам");
    await account.goto("/login");
    await account.getByRole("button", { name: "Выйти" }).click();
    await expect(page.getByRole("link", { name: "Войдите" })).toBeVisible();
    await expect(dialog).toHaveCount(0);
    await expect(page.getByRole("button", { name: /Пожаловаться/ })).toHaveCount(0);
    await expect(page.getByText(report.id, { exact: false })).toHaveCount(0);
    await expect(queue.getByRole("link", { name: "Войти" })).toHaveAttribute("href", "/login");
    await expect(queue.getByRole("listitem")).toHaveCount(0);
  });
}

test("из аккаунта в очередь и к комментарию с возвратом к той же ссылке", async ({ page }) => {
  await page.route(access, async route => {
    expect(await route.request().headerValue("x-expected-user-id")).toBe(user.userId);
    await route.fulfill({ json: { canModerate: true } });
  });
  await page.route(reports + "**", async route => {
    expect(await route.request().headerValue("x-expected-user-id")).toBe(user.userId);
    const cursor = new URL(route.request().url()).searchParams.get("cursor");
    if (cursor) expect(cursor).toBe(report.id);
    await route.fulfill({ json: { items: [cursor ? reply : report], nextCursor: cursor ? null : report.id } });
  });
  await page.goto("/login");
  const queue = page.getByRole("link", { name: "Очередь жалоб" });
  await expect(queue).toHaveAttribute("href", "/moderation");
  await queue.press("Enter");
  const items = page.getByRole("listitem");
  await expect(items).toContainText("Спам");
  await expect(items).toContainText("На рассмотрении");
  await expect(items.getByRole("link", { name: "Открыть пост" })).toHaveAttribute("href", path);
  await page.getByRole("button", { name: "Показать ещё" }).press("Enter");
  await expect(items).toHaveCount(2);
  await expect(items.last()).toContainText("Оскорбления");
  const link = items.getByRole("link", { name: "Открыть комментарий" });
  await expect(link).toBeFocused();
  await expect(link).toHaveAttribute("href", path + "#comment-" + comment.id);
  await page.keyboard.press("Enter");
  await expect(page.locator("#comment-" + comment.id)).toBeFocused();
  await page.goBack();
  await expect(link).toBeFocused();
  expect(await page.evaluate(() => JSON.stringify(history.state))).not.toContain(reply.id);
});

test("обычный читатель не видит ссылку, прямой вход проверяет сервер", async ({ page }) => {
  await page.route(access, route => route.fulfill({ json: { canModerate: false } }));
  await page.route(reports, route => route.fulfill({ status: 403 }));
  const checked = page.waitForResponse(access);
  await page.goto("/login");
  await checked;
  await expect(page.getByRole("link", { name: "Очередь жалоб" })).toHaveCount(0);
  await page.goto("/moderation");
  await expect(page.getByRole("main").getByRole("alert")).toContainText("только модераторам");
  await expect(page.getByRole("listitem")).toHaveCount(0);
});

test("смена аккаунта между проверками сессии и полномочий очищает данные предыдущего пользователя", async ({ page }) => {
  let current = user;
  await page.route(session, route => route.fulfill({ json: current }));
  await page.route(access, async route => {
    if (await route.request().headerValue("x-expected-user-id") === user.userId) {
      current = other;
      return route.fulfill({ status: 409 });
    }
    return route.fulfill({ json: { canModerate: false } });
  });
  await page.goto("/login");
  await expect(page.getByRole("link", { name: other.username })).toBeVisible();
  await expect(page.getByRole("link", { name: user.username })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Очередь жалоб" })).toHaveCount(0);
});

test("сбой догрузки не дублирует строки, смена сессии при повторе скрывает всю очередь", async ({ page }) => {
  let status = 503;
  await page.route(reports, route => route.fulfill({ json: { items: [report], nextCursor: report.id } }));
  await page.route(reports + "?cursor=" + report.id, route => route.fulfill({ status }));
  await page.goto("/moderation");
  const items = page.getByRole("listitem");
  await page.getByRole("button", { name: "Показать ещё" }).press("Enter");
  await expect(page.getByRole("main").getByRole("alert")).toContainText("Не удалось загрузить");
  await expect(items).toHaveCount(1);
  status = 409;
  await page.getByRole("button", { name: "Попробовать ещё раз" }).press("Enter");
  await expect(items).toHaveCount(0);
  await page.route(session, route => route.fulfill({ status: 401 }));
  await page.getByRole("button", { name: "Проверить сессию" }).press("Enter");
  await expect(page.getByRole("link", { name: "Войти" })).toBeVisible();
});

test("ожидание, сбой, пустая очередь и отзыв доступа при догрузке", async ({ page }) => {
  const wait = Promise.withResolvers<void>();
  let status = 503;
  let empty = true;
  await page.route(reports + "**", async route => {
    await wait.promise;
    await route.fulfill({ status, json: empty ? { items: [], nextCursor: null } : {
      items: [report], nextCursor: report.id,
    } });
  });
  await page.goto("/moderation");
  await expect(page.getByText("Загружаем жалобы…")).toBeVisible();
  wait.resolve();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("Не удалось загрузить");
  status = 200;
  await page.getByRole("button", { name: "Попробовать ещё раз" }).press("Enter");
  await expect(page.getByText("Пока нет жалоб.")).toBeVisible();
  empty = false;
  await page.reload();
  const items = page.getByRole("listitem");
  await expect(items).toHaveCount(1);
  status = 403;
  await page.getByRole("button", { name: "Показать ещё" }).press("Enter");
  await expect(page.getByRole("main").getByRole("alert")).toContainText("только модераторам");
  await expect(items).toHaveCount(0);
});
