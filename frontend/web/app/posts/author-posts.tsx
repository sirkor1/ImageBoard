"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { hasContent, isUuid } from "../api-values";
import { isCommunitySummary, type CommunitySummary } from "../communities/community";
import { useRefreshOnReturn } from "./use-post-read";

type AuthorPost = { id: string; preview: string; publishedAt: string; community: CommunitySummary | null };
type AuthorPage = { items: AuthorPost[]; hasMore: boolean };

function isAuthorPage(value: unknown): value is AuthorPage {
  return typeof value === "object" && value !== null &&
    "hasMore" in value && typeof value.hasMore === "boolean" &&
    "items" in value && Array.isArray(value.items) && (!value.hasMore || value.items.length > 0) &&
    value.items.every(post => isUuid(post?.id) && typeof post.preview === "string" &&
      typeof post.publishedAt === "string" && Number.isFinite(Date.parse(post.publishedAt)) &&
      (post.community === null || isCommunitySummary(post.community))) &&
    new Set(value.items.map(post => post.id)).size === value.items.length;
}

type ListState = "loading" | "ready" | "missing" | "failed" | "appending" | "appendFailed";

function pageUrl(url: string, last?: AuthorPost) {
  if (!last) return url;
  // Преобразование в Date округлило бы время до миллисекунд.
  const query = new URLSearchParams({ beforePublishedAt: last.publishedAt, beforeId: last.id });
  return `${url}?${query}`;
}

export function AuthorPosts({ authorId }: { authorId: string }) {
  const url = `/api/posts/author/${encodeURIComponent(authorId)}`;
  const [page, setPage] = useState<AuthorPage>({ items: [], hasMore: false });
  const [state, setState] = useState<ListState>("loading");
  const section = useRef<HTMLElement>(null);
  const [loadingHeight, setLoadingHeight] = useState(0);
  const pending = useRef<AbortController | null>(null);
  const depth = useRef(1);
  const focusId = useRef<string | null>(null);

  const read = useCallback(async (previous?: AuthorPage) => {
    if (previous && pending.current) return;
    pending.current?.abort();
    const request = new AbortController();
    pending.current = request;
    // Убираем устаревшие ссылки, сохраняя место списка и позицию прокрутки.
    if (!previous) setLoadingHeight(section.current?.offsetHeight ?? 0);
    setState(previous ? "appending" : "loading");
    const items = previous ? [...previous.items] : [];
    const ids = new Set(items.map(item => item.id));
    const target = previous ? depth.current + 1 : depth.current;
    let loaded = previous ? depth.current : 0;
    let hasMore = true;
    try {
      // При возврате читаем заново и границы, и содержимое уже открытых страниц.
      while (hasMore && loaded < target) {
        const response = await fetch(pageUrl(url, items.at(-1)), { cache: "no-store", signal: request.signal });
        if (request.signal.aborted) return;
        if (response.status === 403 || response.status === 404) return setState("missing");
        const next: unknown = response.status === 200 ? await response.json() : null;
        if (request.signal.aborted) return;
        if (!isAuthorPage(next) || next.items.some(item => ids.has(item.id))) {
          return setState(previous ? "appendFailed" : "failed");
        }
        next.items.forEach(item => ids.add(item.id));
        items.push(...next.items);
        hasMore = next.hasMore;
        loaded++;
      }
      depth.current = loaded;
      focusId.current = previous ? items[previous.items.length]?.id : null;
      setPage({ items, hasMore });
      setState("ready");
    } catch {
      if (!request.signal.aborted) setState(previous ? "appendFailed" : "failed");
    } finally {
      if (pending.current === request) pending.current = null;
    }
  }, [url]);

  useRefreshOnReturn(read);
  useEffect(() => {
    void read();
    return () => pending.current?.abort();
  }, [read]);

  if (state === "missing") return null;
  const showPosts = state !== "loading" && state !== "failed";
  return (
    <section ref={section} className="author-posts" aria-labelledby="author-posts-title"
      style={state === "loading" ? { minHeight: loadingHeight } : undefined}>
      <h2 id="author-posts-title">Посты автора</h2>
      {state === "loading" && <p className="hint" role="status">Загружаем посты…</p>}
      {state === "failed" && (
        <>
          <p className="error" role="alert">Не удалось загрузить посты.</p>
          <button type="button" onClick={() => read()}>Обновить посты</button>
        </>
      )}
      {showPosts && (page.items.length === 0
        ? <p className="hint">Здесь пока нет постов.</p>
        : (
          <ol>
            {page.items.map(post => (
              <li key={post.id}>
                <Link href={`/posts/${post.id}`} dir="auto" ref={link => {
                  if (link && post.id === focusId.current) {
                    focusId.current = null;
                    link.focus();
                  }
                }}>{hasContent(post.preview) ? post.preview.trim() : "Открыть пост"}</Link>
                <p className="hint">
                  {post.community && <><Link href={`/communities/${post.community.id}`}>{post.community.name}</Link> · </>}
                  <time dateTime={post.publishedAt}>
                    {new Date(post.publishedAt).toLocaleString("ru-RU", { dateStyle: "long", timeStyle: "short" })}
                  </time>
                </p>
              </li>
            ))}
          </ol>
        ))}
      {state === "appendFailed" && <p role="alert" className="error">Не удалось загрузить предыдущие посты.</p>}
      {page.hasMore && showPosts && (
        <button type="button" disabled={state === "appending"} onClick={() => read(page)}>
          {state === "appending" ? "Загружаем…" : state === "appendFailed" ? "Попробовать ещё раз" : "Показать ещё"}
        </button>
      )}
    </section>
  );
}
