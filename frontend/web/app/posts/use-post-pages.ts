import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { isUuid } from "../api-values";
import { isCommunitySummary, type CommunitySummary } from "../communities/community";
import { useRefreshOnReturn } from "./use-post-read";

export type Preview = { id: string; preview: string; publishedAt: string; community: CommunitySummary | null };
export type PostPage<T> = { items: T[]; next: string | null };

export function isPreview(post: unknown): post is Preview {
  return typeof post === "object" && post !== null && "id" in post && isUuid(post.id) &&
    "preview" in post && typeof post.preview === "string" &&
    "publishedAt" in post && typeof post.publishedAt === "string" && Number.isFinite(Date.parse(post.publishedAt)) &&
    "community" in post && (post.community === null || isCommunitySummary(post.community));
}

type ListState = "loading" | "ready" | "missing" | "failed" | "appending" | "appendFailed" | "invalidCursor";

function rememberList(url: string, depth: number, target?: string) {
  history.replaceState({ ...history.state, postList: { url, depth, target } }, "");
}

export function usePostPages<T extends Preview>(url: string, parse: (body: unknown) => PostPage<T> | null) {
  const [page, setPage] = useState<PostPage<T>>({ items: [], next: null });
  const [state, setState] = useState<ListState>("loading");
  const section = useRef<HTMLElement>(null);
  const [loadingHeight, setLoadingHeight] = useState(0);
  const pending = useRef<AbortController | null>(null);
  const depth = useRef(1);
  const targets = useRef(new WeakMap<Element, string>());
  const focusTarget = useRef<string | null>(null);

  const read = useCallback(async (previous?: PostPage<T>, restoreTarget?: string) => {
    if (previous && pending.current) return;
    pending.current?.abort();
    const request = new AbortController();
    pending.current = request;
    // Убираем устаревшие ссылки, сохраняя место списка и позицию прокрутки.
    if (!previous) setLoadingHeight(section.current?.offsetHeight ?? 0);
    setState(previous ? "appending" : "loading");
    const items = previous ? [...previous.items] : [];
    const ids = new Set(items.map(item => item.id.toLowerCase()));
    const target = previous ? depth.current + 1 : depth.current;
    let loaded = previous ? depth.current : 0;
    let query: string | null = previous?.next ?? "";

    // При восстановлении сохраняем только заново проверенные страницы и их границу.
    function showLoaded(result: "ready" | "appendFailed" | "invalidCursor") {
      if (!loaded) return setState("failed");
      // При уходе через шапку у карточек не вызывается onNavigate.
      // Для возврата сохраняем глубину, а курсоры при каждом чтении получаем заново.
      if (loaded !== depth.current) rememberList(url, loaded);
      depth.current = loaded;
      focusTarget.current = restoreTarget ?? null;
      if (previous && result === "ready") focusTarget.current = items[previous.items.length]?.id ?? "end";
      if (restoreTarget === "first" && items.length) focusTarget.current = items[0].id;
      setPage({ items, next: result === "invalidCursor" ? null : query });
      setState(result);
    }

    try {
      // При возврате читаем заново и границы, и содержимое уже открытых страниц.
      while (query !== null && loaded < target) {
        const response: Response = await fetch(url + query, { cache: "no-store", signal: request.signal });
        if (request.signal.aborted) return;
        if (query && (response.status === 400 || response.status === 410)) return showLoaded("invalidCursor");
        if (response.status === 401 || response.status === 403 || response.status === 404) return setState("missing");
        const next: PostPage<T> | null = response.status === 200 ? parse(await response.json()) : null;
        if (request.signal.aborted) return;
        if (!next || next.next === query || (next.next && !next.items.length)) {
          return showLoaded("appendFailed");
        }
        for (const item of next.items) {
          const key = item.id.toLowerCase();
          if (ids.has(key)) return showLoaded("appendFailed");
          ids.add(key);
        }
        items.push(...next.items);
        query = next.next;
        loaded++;
      }
      showLoaded("ready");
    } catch {
      if (!request.signal.aborted) showLoaded("appendFailed");
    } finally {
      if (pending.current === request) pending.current = null;
    }
  }, [url, parse]);

  const refresh = useCallback(() => {
    const active = document.activeElement;
    void read(undefined, active ? targets.current.get(active) : undefined);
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
    if (saved?.url === url) depth.current = saved.depth;
    void read(undefined, saved?.url === url ? saved.target : undefined);
    return () => pending.current?.abort();
  }, [read, url]);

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
        rememberList(url, depth.current, target);
      },
    };
  }, [url, focus]);

  function restart() {
    depth.current = 1;
    rememberList(url, 1);
    void read(undefined, "first");
  }

  return {
    page, state, section, loadingHeight, linkProps, restart, loadMore: () => read(page),
    atEnd: state === "ready" && page.items.length > 0 && !page.next,
    endRef: (element: HTMLElement | null) => focus("end", element),
  };
}
