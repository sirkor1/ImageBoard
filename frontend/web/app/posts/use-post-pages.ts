import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { validTags } from "../tags/tag-key";
import { isUuid } from "../api-values";
import { isCommunitySummary, type CommunitySummary } from "../communities/community";
import { useRefreshOnReturn } from "./use-post-read";
import { synchronizeTime } from "../server-time";

export type Preview = { id: string; tags?: string[]; preview: string; publishedAt: string; community: CommunitySummary | null };
export type PostPage<T> = { items: T[]; next: string | null; scopeVersion?: string; tag?: string; readerId?: string | null };

export function isPreview(post: unknown): post is Preview {
  return typeof post === "object" && post !== null && "id" in post && isUuid(post.id) &&
    (!("tags" in post) || validTags(post.tags)) &&
    "preview" in post && typeof post.preview === "string" &&
    "publishedAt" in post && typeof post.publishedAt === "string" && Number.isFinite(Date.parse(post.publishedAt)) &&
    "community" in post && (post.community === null || isCommunitySummary(post.community));
}

export function parsePostPage<T extends Preview>(
  value: unknown, isItem: (item: unknown) => item is T, community = false,
): PostPage<T> | null {
  if (typeof value !== "object" || !value ||
    !("hasMore" in value) || typeof value.hasMore !== "boolean" ||
    !("items" in value) || !Array.isArray(value.items) || !value.items.every(isItem)) return null;

  if (community && "nextCursor" in value) {
    if (!value.hasMore || typeof value.nextCursor !== "string" || !/^[A-Za-z0-9_-]+$/.test(value.nextCursor)) return null;
    return { items: value.items, next: "?cursor=" + value.nextCursor };
  }
  if (!value.hasMore) return { items: value.items, next: null };
  const last = value.items.at(-1);
  if (!last) return null;
  // Преобразование в Date округлило бы время до миллисекунд.
  const query = new URLSearchParams({ beforePublishedAt: last.publishedAt, beforeId: last.id });
  return { items: value.items, next: `?${query}` };
}

type ListState = "loading" | "ready" | "missing" | "failed" | "appending" | "appendFailed" | "invalidCursor" | "sessionChanged";

function rememberList(url: string, depth: number, target?: string) {
  history.replaceState({ ...history.state, postList: { url, depth, target } }, "");
}

// В памяти вкладки остаётся только последний переход. История не содержит ни номера, ни позиции жалобы.
let privateReturn: { key: string; userId: string; target: string } | undefined;

function rememberPrivateTarget(userId: string, target: string) {
  const key = crypto.getRandomValues(new Uint32Array(4)).join("-");
  privateReturn = { key, userId, target };
  return key;
}

function takePrivateTarget(userId: string, key: unknown) {
  const saved = privateReturn;
  privateReturn = undefined;
  return saved && saved.key === key && saved.userId === userId ? saved.target : "unavailable";
}

export function usePostPages<T extends { id: string }>(
  url: string, parse: (body: unknown) => PostPage<T> | null, expectedUserId?: string, allowScan = false,
) {
  const [page, setPage] = useState<PostPage<T>>({ items: [], next: null });
  const [state, setState] = useState<ListState>("loading");
  const section = useRef<HTMLElement>(null);
  const [loadingHeight, setLoadingHeight] = useState(0);
  const pending = useRef<AbortController | null>(null);
  const depth = useRef(1);
  const targets = useRef(new WeakMap<Element, string>());
  const focusTarget = useRef<string | null>(null);
  const restoring = useRef<string | undefined>(undefined);
  const [targetMissing, setTargetMissing] = useState(false);

  const read = useCallback(async (previous?: PostPage<T>, restoreTarget?: string) => {
    if (previous && pending.current) return;
    pending.current?.abort();
    const request = new AbortController();
    pending.current = request;
    if (expectedUserId) restoring.current = restoreTarget;
    // Убираем устаревшие ссылки, сохраняя место списка и позицию прокрутки.
    if (!previous) setLoadingHeight(section.current?.offsetHeight ?? 0);
    setState(previous ? "appending" : "loading");
    const items = previous ? [...previous.items] : [];
    const ids = new Set(items.map(item => item.id.toLowerCase()));
    const target = previous ? depth.current + 1 : depth.current;
    const restoreDepth = !previous && depth.current > 1;
    let extra = 0;
    let loaded = previous ? depth.current : 0;
    let query: string | null = previous?.next ?? "";
    let scopeVersion = previous?.scopeVersion;
    let tag = previous?.tag;
    let readerId = previous?.readerId;

    function discardPrivatePages() {
      depth.current = 1;
      rememberList(url, 1);
      setPage({ items: [], next: null });
      setState("invalidCursor");
    }

    // При восстановлении сохраняем только заново проверенные страницы и их границу.
    function showLoaded(result: "ready" | "appendFailed" | "invalidCursor") {
      if (!loaded) return setState("failed");
      // При уходе через шапку у карточек не вызывается onNavigate.
      // Для возврата сохраняем глубину, а курсоры при каждом чтении получаем заново.
      if (loaded !== depth.current) rememberList(url, loaded);
      depth.current = loaded;
      focusTarget.current = restoreTarget ?? null;
      if (expectedUserId) {
        setTargetMissing(!!restoreTarget && restoreTarget !== "first" && !ids.has(restoreTarget.toLowerCase()));
      }
      if (previous && result === "ready") focusTarget.current = items[previous.items.length]?.id ?? "end";
      if (restoreTarget === "first" && items.length) focusTarget.current = items[0].id;
      setPage({ items, next: result === "invalidCursor" ? null : query, scopeVersion, tag, readerId });
      setState(result);
    }

    try {
      // При возврате читаем заново и границы, и содержимое уже открытых страниц.
      while (query !== null && loaded < target + extra) {
        const response: Response = await fetch(url + (url.includes("?") ? query.replace(/^\?/, "&") : query), {
          cache: "no-store", signal: request.signal,
          headers: expectedUserId ? { "X-Expected-User-Id": expectedUserId } : undefined,
        });
        if (request.signal.aborted) return;
        if (expectedUserId && (response.status === 401 || response.status === 409)) return setState("sessionChanged");
        if (query && (response.status === 400 || response.status === 410)) {
          // Недоступный курсор закрытой очереди может означать отзыв части назначений.
          return expectedUserId ? discardPrivatePages() : showLoaded("invalidCursor");
        }
        if (response.status === 401 || response.status === 403 || response.status === 404) return setState("missing");
        const next: PostPage<T> | null = response.status === 200 ? parse(await response.json().catch(() => null)) : null;
        if (request.signal.aborted) return;
        // Курсор может оставаться доступным после отзыва прав на другие строки.
        if (expectedUserId && loaded && response.status === 200 && (!next || next.scopeVersion !== scopeVersion)) {
          return discardPrivatePages();
        }
        if (!next || next.next === query || (!allowScan && next.next && !next.items.length) || (loaded && tag !== next.tag)) {
          return showLoaded("appendFailed");
        }
        // В персональной ленте владелец известен из того же ответа, что и карточки.
        const reader = response.headers.get("X-Reading-User-Id");
        const current = reader === "guest" ? null : isUuid(reader) ? reader.toLowerCase() : undefined;
        if (loaded && readerId !== current) {
          setPage({ items: [], next: null });
          return setState("sessionChanged");
        }
        readerId = current;
        if (readerId) synchronizeTime(response.headers.get("X-Server-Time"));
        for (const item of next.items) {
          const key = item.id.toLowerCase();
          if (ids.has(key)) return showLoaded("appendFailed");
          ids.add(key);
        }
        items.push(...next.items);
        scopeVersion = next.scopeVersion;
        tag = next.tag;
        query = next.next;
        loaded++;
        // Пустая промежуточная порция не означает конец. Ограничиваем и автоматическую догрузку.
        // При возврате воспроизводим уже открытые порции, включая переходы по кнопке.
        if (!restoreDepth && query && !next.items.length && extra < 2) extra++;
      }
      showLoaded("ready");
    } catch {
      if (!request.signal.aborted) showLoaded("appendFailed");
    } finally {
      if (pending.current === request) {
        pending.current = null;
        if (!request.signal.aborted) restoring.current = undefined;
      }
    }
  }, [url, parse, expectedUserId, allowScan]);

  const refresh = useCallback(() => {
    const active = document.activeElement;
    // При восстановлении документа pageshow и visibilitychange могут прервать одно и то же чтение.
    void read(undefined, (active && targets.current.get(active)) ?? restoring.current);
  }, [read]);
  useRefreshOnReturn(refresh);

  useLayoutEffect(() => {
    // Если целевая ссылка исчезла, оставляем клавиатуру у начала списка.
    if (state !== "ready" && state !== "appendFailed" && state !== "invalidCursor") return;
    if (!section.current || !focusTarget.current) return;
    focusTarget.current = null;
    if (document.activeElement === document.body) section.current?.focus();
  });
  useEffect(() => {
    const saved = history.state?.postList;
    let target: string | undefined;
    if (saved?.url === url) {
      depth.current = saved.depth;
      target = saved.target;
      if (expectedUserId && saved.target != null) {
        target = restoring.current ?? takePrivateTarget(expectedUserId, saved.target);
        if (target === "unavailable") depth.current = 1;
      }
    }
    void read(undefined, target);
    return () => pending.current?.abort();
  }, [read, url, expectedUserId]);

  const focus = useCallback((target: string, element: HTMLElement | null) => {
    if (element && target === focusTarget.current) {
      focusTarget.current = null;
      if (document.activeElement === document.body || section.current?.contains(document.activeElement)) {
        element.focus();
      }
    }
  }, []);

  const linkProps = useCallback((postId: string, kind: "post" | "author" | "community" = "post") => {
    // У одного автора может быть несколько карточек. Сохраняем ссылку в конкретной карточке.
    const target = kind === "post" ? postId : `${kind}:${postId}`;
    return {
      ref: (link: HTMLAnchorElement | null) => {
        if (link) targets.current.set(link, target);
        focus(target, link);
      },
      onNavigate() {
        rememberList(url, depth.current, expectedUserId ? rememberPrivateTarget(expectedUserId, target) : target);
      },
    };
  }, [url, focus, expectedUserId]);

  const restart = useCallback(() => {
    depth.current = 1;
    rememberList(url, 1);
    void read(undefined, "first");
  }, [read, url]);

  return {
    page, state, section, loadingHeight, linkProps, restart, targetMissing, loadMore: () => read(page),
    atEnd: state === "ready" && page.items.length > 0 && !page.next,
    endRef: (element: HTMLElement | null) => focus("end", element),
  };
}
