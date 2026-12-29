import { expect, test } from "@playwright/test";

const uuid = (id: number) => `30000000-0000-4000-8000-${String(id).padStart(12, "0")}`;
const author = {
  userId: uuid(1), displayName: "Анастасия Константинова-Ветрова", username: "atlas",
  bio: "Обхожу город вдоль трамвайных путей. Собираю названия старых остановок.",
};
const community = {
  id: uuid(2), name: "Городские прогулки",
  rules: "Пиши, где начинается маршрут и сколько времени он занимает.\nПредупреждай о лестницах и закрытых проходах.",
};
const preview = "Куда исчезает трамвай за старой мельницей? Сегодня я наконец прошла весь путь вдоль рельсов до самой реки.";
const post = {
  id: uuid(3), publishedAt: "2026-06-14T06:42:00Z", author, community, preview,
  text: preview + "\n\nЗа поворотом нашлась крошечная площадь. На ней до сих пор стоит синяя будка с расписанием. Кто знает, можно ли со стороны пристани выйти прямо к саду?",
};
const items = [post, {
  ...post, id: uuid(4), community: null, publishedAt: "2026-06-14T06:12:00Z",
  preview: "На обороте старой карты обнаружился чей-то список покупок. Молоко, гвозди, белая краска и два билета на паром.",
}];
const comment = {
  status: "Active", depth: 0, canReply: true, hasReplies: true,
  id: uuid(5), author: { userId: uuid(7), displayName: "Марк Тихонов" }, createdAt: "2026-06-14T07:03:00Z",
  text: "У пристани есть зелёная калитка. За ней дорожка к саду.", parentId: null,
};
const comments = [comment, {
  ...comment, id: uuid(6), author, parentId: comment.id, createdAt: "2026-06-14T07:12:00Z",
  depth: 1, hasReplies: false,
  text: "Это та, что рядом с лодочной станцией?",
}];
const states = {
  register: "/register", login: "/login", account: "/login",
  history: "/history", feed: "/feed/fresh", hot: "/feed/hot", guest: "/", empty: "/feed/fresh", profile: `/users/${author.userId}`,
  create: "/communities/new", community: `/communities/${community.id}`,
  topic: "/tags/прогулки", ignored: "/settings/ignored-tags",
  compose: `/posts/new?communityId=${community.id}`, invalid: "/posts/new",
  post: `/posts/${post.id}`, long: `/posts/${post.id}`, reply: `/posts/${post.id}`,
  report: `/posts/${post.id}`, moderation: "/moderation", hide: "/moderation",
};

for (const [name, path] of Object.entries(states)) {
  test(name, async ({ page }) => {
    const responses = new Map<string, unknown>([
      ["/api/identity/session", author],
      ["/api/me/ignored-tags", ["премьеры", "прогулки"]],
      ["/api/posts/by-tag", { tag: "прогулки", items: [{ ...post, tags: ["прогулки", "старый-город"] }], nextCursor: null }],
      ["/api/moderation/access", { canModerate: false }],
      ["/api/moderation/reports", { nextCursor: null, items: [
        { id: uuid(8), targetType: "post", targetId: post.id, postId: post.id, reason: "spam",
          createdAt: "2026-06-14T07:21:00Z", status: "pending", pendingAction: "hide" },
        { id: uuid(9), targetType: "comment", targetId: comment.id, postId: post.id, reason: "danger",
          createdAt: "2026-06-14T07:30:00Z", status: "pending" },
      ] }],
      [`/api/users/${author.userId}/profile`, author],
      [`/api/communities/${community.id}`, community],
      [`/api/posts/community/${community.id}`, { items: [post], hasMore: false }],
      [`/api/communities/${community.id}/membership`, { role: "member", canPublish: true }],
      ["/api/communities/publishable", [community]],
      ["/api/feed/fresh", { items: name === "empty" ? [] : items, nextCursor: null }],
      ["/api/feed/hot", { items, nextCursor: null }],
      ["/api/reading-history", { items, nextCursor: null }],
      [`/api/posts/author/${author.userId}`, { items, hasMore: false }],
      [`/api/posts/${post.id}`, name === "long" ? {
        ...post, community: null, text: post.text + "\n\n" + "Переулок".repeat(34) + "\n\nКонец маршрута.",
      } : post],
    ]);
    await page.route("**/api/**", route => {
      const { pathname: url, searchParams } = new URL(route.request().url());
      if (url === "/api/reading-history" && route.request().method() === "POST")
        return route.fulfill({ status: 204 });
      if (url.startsWith("/api/votes/") && url.endsWith("/summary")) {
        const ids: string[] = route.request().postDataJSON().ids;
        const items = ids.map(id => id === post.id ? { id, score: 12, choice: 1 } : { id, score: 3, choice: 0 });
        if (name === "guest") return route.fulfill({ json: { viewerId: null, items: items.map(item => ({ ...item, choice: 0 })) } });
        return route.fulfill({ json: { viewerId: author.userId, items } });
      }
      if (url === `/api/posts/${post.id}/comments/page`) {
        const items = comments.filter(item => item.parentId === searchParams.get("parentId"));
        return route.fulfill({ json: { items, nextCursor: null } });
      }
      if ((name === "login" || name === "guest") && url === "/api/identity/session") return route.fulfill({ status: 401 });
      if (route.request().method() !== "GET" || !responses.has(url)) throw new Error("Неожиданный запрос " + url);
      return route.fulfill({ json: responses.get(url) });
    });
    await page.goto(path);
    const main = page.getByRole("main");
    switch (name) {
      case "register":
      case "login":
        await expect(main.getByLabel("Имя пользователя")).toBeVisible();
        break;
      case "account":
        await expect(main.getByRole("link", { name: author.displayName })).toBeVisible();
        break;
      case "moderation":
        await expect(main.getByText("Конец очереди")).toBeVisible();
        await expect(main.getByRole("button", { name: "Завершить скрытие" })).toBeVisible();
        await main.getByRole("link", { name: "Открыть комментарий" }).focus();
        break;
      case "hide":
        await main.getByRole("button", { name: "Скрыть комментарий" }).press("Enter");
        await expect(main.getByRole("dialog").getByRole("button", { name: "Отмена" })).toBeFocused();
        break;
      case "history":
        await expect(main.getByText("Конец истории")).toBeVisible();
        break;
      case "feed":
      case "hot":
        await expect(main.getByText("Конец ленты")).toBeVisible();
        break;
      case "guest":
        await main.getByRole("button", { name: "За", exact: true }).first().press("Enter");
        await expect(page.getByRole("dialog").getByRole("link", { name: "Войти" })).toBeFocused();
        break;
      case "empty":
        await expect(main.getByText("Новых публикаций нет")).toBeVisible();
        break;
      case "profile":
        await expect(main.getByText("Конец списка")).toBeVisible();
        await expect(main.getByLabel("О себе")).toHaveValue(author.bio);
        break;
      case "create":
        await expect(main.getByLabel("Правила сообщества")).toBeVisible();
        break;
      case "community":
        await expect(main.getByText("Вы участник сообщества")).toBeVisible();
        await expect(main.getByRole("group", { name: "Оценка поста" })).toHaveText("12");
        break;
      case "topic":
        await expect(main.getByText("Конец ленты")).toBeVisible();
        await expect(main.getByRole("button", { name: /Игнорировать в лентах #старый/ })).toBeVisible();
        break;
      case "ignored":
        await expect(main.getByRole("link", { name: "#прогулки" })).toBeVisible();
        break;
      case "compose":
        await expect(main.getByRole("combobox")).toHaveValue(community.id);
        await main.getByLabel("Текст поста").fill(preview);
        await main.getByLabel("Теги", { exact: true }).fill("Прогулки,Старый город,");
        break;
      case "invalid":
        await main.getByRole("combobox").selectOption("none");
        await main.getByLabel("Текст поста").fill("   ");
        await main.getByRole("button", { name: "Опубликовать" }).press("Enter");
        await expect(main.getByRole("alert")).toContainText("Проверьте текст поста");
        break;
      default:
        await main.getByRole("button", { name: "Показать ответы" }).press("Enter");
        await expect(main.locator("#comment-" + comments[1].id)).toBeFocused();
        await main.getByRole("heading", { name: "Комментарии" }).click();
        await expect(main.locator(".parent-link")).toBeVisible();
        await expect(main.getByLabel("Ваш комментарий")).toBeVisible();
        if (name === "reply") {
          await main.getByRole("button", { name: "Ответить", exact: true }).first().press("Enter");
          const input = main.getByLabel("Ваш ответ");
          await expect(input).toBeFocused();
          await input.fill("Спасибо, попробую пройти в субботу.");
        }
    }
    if (["feed", "hot", "history", "profile", "post", "long", "reply"].includes(name)) {
      await expect(main.getByRole("group", { name: /Оценка/ })).toHaveCount(path.startsWith("/posts/") ? 3 : 2);
    }
    if (name === "report") {
      await expect(main.getByRole("group", { name: /Оценка/ })).toHaveCount(3);
      await main.getByRole("button", { name: "Пожаловаться на пост" }).press("Enter");
      await expect(main.getByRole("combobox", { name: "Причина жалобы" })).toBeFocused();
    }
    await page.evaluate(() => document.fonts.ready);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await expect(page).toHaveScreenshot(`${name}.png`, { fullPage: !["report", "hide", "guest"].includes(name) });
  });
}
