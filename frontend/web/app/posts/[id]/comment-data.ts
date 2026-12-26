import { hasContent, isUuid } from "../../api-values";

export type Comment = {
  id: string;
  parentId: string | null;
  text: string;
  createdAt: string;
  author: { userId: string; displayName: string };
};

export function createdCommentId(body: unknown, response: Response): string | undefined {
  if (body && typeof body === "object" && "id" in body && isUuid(body.id)) return body.id;
  const location = response.headers.get("Location");
  if (!location) return;
  const collection = new URL(response.url);
  const target = URL.parse(location, collection);
  if (!target || target.origin !== collection.origin) return;

  // Используем только ID внутри текущего поста. По присланному адресу не переходим.
  const path = collection.pathname.toLowerCase();
  const prefix = path + "/";
  if (target.pathname.toLowerCase().startsWith(prefix)) {
    const id = target.pathname.slice(prefix.length);
    if (isUuid(id)) return id;
  }
  // До появления адреса API сервер возвращал якорь веб-клиента.
  const postPath = path.match(/^\/api(\/posts\/[^/]+)\/comments$/)?.[1];
  if (target.pathname.toLowerCase() === postPath && target.hash.startsWith("#comment-")) {
    const id = target.hash.slice("#comment-".length);
    if (isUuid(id)) return id;
  }
}

export function isComment(value: unknown): value is Comment {
  if (!value || typeof value !== "object") return false;
  const item = value as Partial<Comment>;
  return isUuid(item.id) && (item.parentId === null || (isUuid(item.parentId) && item.id !== item.parentId)) &&
    hasContent(item.text) && isUuid(item.author?.userId) && typeof item.author.displayName === "string" &&
    typeof item.createdAt === "string" && Number.isFinite(Date.parse(item.createdAt));
}

export function isDiscussion(value: unknown): value is Comment[] {
  if (!Array.isArray(value)) return false;
  const parents = new Map<string, string | null>();
  for (const item of value) {
    if (!isComment(item) || parents.has(item.id)) return false;
    parents.set(item.id, item.parentId);
  }
  // Каждый путь должен вести к корню. Запоминаем проверенные участки для глубоких веток.
  const checked = new Set<string>();
  for (const id of parents.keys()) {
    if (checked.has(id)) continue;
    let current: string | null = id;
    const path = new Set<string>();
    while (current && !checked.has(current)) {
      if (path.has(current) || !parents.has(current)) return false;
      path.add(current);
      current = parents.get(current)!;
    }
    for (const ancestor of path) checked.add(ancestor);
  }
  return true;
}

// Date.parse отбрасывает доли миллисекунды, которые участвуют в порядке PostgreSQL.
function microseconds(time: string) {
  const fraction = time.match(/\.(\d+)/)?.[1] ?? "";
  return Date.parse(time) * 1000 + Number(fraction.padEnd(6, "0").slice(3, 6));
}

export function appendItem(items: Comment[], created: Comment): Comment[] {
  if (items.some(item => item.id === created.id)) return items;
  const time = microseconds(created.createdAt);
  const next = items.slice();
  let index = items.length;
  while (index > 0) {
    const previous = items[index - 1];
    const earlier = microseconds(previous.createdAt);
    if (earlier < time || (earlier === time && previous.id < created.id)) break;
    index--;
  }
  next.splice(index, 0, created);
  return next;
}
