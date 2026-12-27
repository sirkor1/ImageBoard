import { hasContent, isUuid } from "../../api-values";

export type Comment = {
  id: string;
  parentId: string | null;
  text: string;
  createdAt: string;
  author: { userId: string; displayName: string };
  depth: number;
  status: "Active" | "DeletedByAuthor" | "DeletedByModerator";
  hasReplies: boolean;
  canReply: boolean;
};

export type Level = {
  items: Comment[];
  // undefined — показаны только локальные записи или путь по якорю, null — дошли до конца.
  nextCursor?: string | null;
  state?: "loading" | "failed";
};

export type Levels = Map<string | null, Level>;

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
    typeof item.depth === "number" && Number.isSafeInteger(item.depth) && item.depth <= 2_147_483_647 &&
    (item.parentId ? item.depth > 0 : item.depth === 0) &&
    (item.status === "Active" || item.status === "DeletedByAuthor" || item.status === "DeletedByModerator") &&
    typeof item.hasReplies === "boolean" && typeof item.canReply === "boolean" &&
    hasContent(item.text) && isUuid(item.author?.userId) && typeof item.author.displayName === "string" &&
    typeof item.createdAt === "string" && Number.isFinite(Date.parse(item.createdAt));
}

function visibleComment(item: Comment): Comment {
  if (item.status === "Active") return item;
  const text = item.status === "DeletedByAuthor" ? "Комментарий удалён пользователем" : "Комментарий удалён модератором";
  return { ...item, text };
}

export function parsePage(value: unknown, parent: Comment | null, cursor?: string): Level | null {
  if (!value || typeof value !== "object") return null;
  const { items, nextCursor } = value as Partial<Level>;
  if (!Array.isArray(items) || !(nextCursor === null || (hasContent(nextCursor) && nextCursor !== cursor && items.length))) {
    return null;
  }
  const ids = new Set<string>();
  for (const item of items) {
    if (!isComment(item) || item.parentId !== (parent?.id ?? null) ||
      item.depth !== (parent ? parent.depth + 1 : 0) || ids.has(item.id)) return null;
    ids.add(item.id);
  }
  return { items: items.map(visibleComment), nextCursor };
}

// Date.parse отбрасывает доли миллисекунды, которые участвуют в порядке PostgreSQL.
function microseconds(time: string) {
  const fraction = time.match(/\.(\d+)/)?.[1] ?? "";
  return Date.parse(time) * 1000 + Number(fraction.padEnd(6, "0").slice(3, 6));
}

// Страница могла уйти на сервер до локального добавления или удаления.
export function mergeItems(items: Comment[], incoming: Comment[]): Comment[] {
  const byId = new Map(items.map(item => [item.id, item]));
  for (const item of incoming) {
    const previous = byId.get(item.id);
    if (!previous || previous.status === "Active" || item.status === "DeletedByModerator") {
      byId.set(item.id, visibleComment(item));
    }
  }
  return [...byId.values()].sort((a, b) => microseconds(a.createdAt) - microseconds(b.createdAt) ||
    (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
}

export function insertComments(levels: Levels, items: Comment[], parent?: Comment): Levels {
  const next = new Map(levels);
  for (const item of items) {
    const level = next.get(item.parentId) ?? { items: [], nextCursor: parent?.hasReplies === false ? null : undefined };
    next.set(item.parentId, { ...level, items: mergeItems(level.items, [item]) });
  }
  return next;
}
