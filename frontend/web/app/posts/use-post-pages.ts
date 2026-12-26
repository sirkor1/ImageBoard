import { useCallback, useEffect, useRef, useState } from "react";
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

export function usePostPages<T extends Preview>(url: string, parse: (body: unknown) => PostPage<T> | null) {
  const [page, setPage] = useState<PostPage<T>>({ items: [], next: null });
  const [state, setState] = useState<ListState>("loading");
  const section = useRef<HTMLElement>(null);
  const [loadingHeight, setLoadingHeight] = useState(0);
  const pending = useRef<AbortController | null>(null);
  const depth = useRef(1);
  const focusId = useRef<string | null>(null);

  const read = useCallback(async (previous?: PostPage<T>, restoreId?: string) => {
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
    try {
      // При возврате читаем заново и границы, и содержимое уже открытых страниц.
      while (query !== null && loaded < target) {
        const response: Response = await fetch(url + query, { cache: "no-store", signal: request.signal });
        if (request.signal.aborted) return;
        if (response.status === 400 && previous) return setState("invalidCursor");
        if (response.status === 401 || response.status === 403 || response.status === 404) return setState("missing");
        const next: PostPage<T> | null = response.status === 200 ? parse(await response.json()) : null;
        if (request.signal.aborted) return;
        if (!next || next.next === query || (next.next && !next.items.length)) {
          return setState(previous ? "appendFailed" : "failed");
        }
        for (const item of next.items) {
          const key = item.id.toLowerCase();
          if (ids.has(key)) return setState(previous ? "appendFailed" : "failed");
          ids.add(key);
        }
        items.push(...next.items);
        query = next.next;
        loaded++;
      }
      depth.current = loaded;
      focusId.current = previous ? items[previous.items.length]?.id : restoreId ?? null;
      setPage({ items, next: query });
      setState("ready");
    } catch {
      if (!request.signal.aborted) setState(previous ? "appendFailed" : "failed");
    } finally {
      if (pending.current === request) pending.current = null;
    }
  }, [url, parse]);

  useRefreshOnReturn(read);
  useEffect(() => {
    const saved = history.state?.postList;
    if (saved?.url === url) depth.current = saved.depth;
    void read(undefined, saved?.url === url ? saved.id : undefined);
    return () => pending.current?.abort();
  }, [read, url]);

  function rememberPosition(id: string) {
    // В историю попадает только позиция. При возврате читаем страницы с актуальными правами.
    history.replaceState({ ...history.state, postList: { url, id, depth: depth.current } }, "");
  }

  function focusNewPost(id: string, link: HTMLAnchorElement | null) {
    if (link && id === focusId.current) {
      focusId.current = null;
      link.focus();
    }
  }

  function restart() {
    depth.current = 1;
    void read();
  }

  return { page, state, section, loadingHeight, focusNewPost, rememberPosition, restart, loadMore: () => read(page) };
}
