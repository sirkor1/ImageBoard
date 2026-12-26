"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { isUuid } from "../api-values";
import { isCommunitySummary, type CommunitySummary } from "../communities/community";
import { usePostRead } from "./use-post-read";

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

export function AuthorPosts({ authorId }: { authorId: string }) {
  const url = `/api/posts/author/${encodeURIComponent(authorId)}`;
  const { result, refresh } = usePostRead(url, authorId, isAuthorPage);

  if (result === "missing") return null;
  return (
    <section className="author-posts" aria-labelledby="author-posts-title">
      <h2 id="author-posts-title">Посты автора</h2>
      {result === "loading" && <p className="hint" role="status">Загружаем посты…</p>}
      {result === "failed" && (
        <>
          <p className="error" role="alert">Не удалось загрузить посты.</p>
          <button type="button" onClick={refresh}>Обновить посты</button>
        </>
      )}
      {typeof result === "object" && (result.items.length === 0
        ? <p className="hint">Здесь пока нет постов.</p>
        : <PostList url={url} initial={result} refresh={refresh} />)}
    </section>
  );
}

function PostList({ url, initial, refresh }: { url: string; initial: AuthorPage; refresh: () => void }) {
  const [{ items, hasMore }, setPage] = useState(initial);
  const [state, setState] = useState<"ready" | "loading" | "failed">("ready");
  const pending = useRef<AbortController | null>(null);
  const focusId = useRef<string | null>(null);

  useEffect(() => () => pending.current?.abort(), []);

  async function loadMore() {
    if (pending.current) return;
    const request = new AbortController();
    pending.current = request;
    setState("loading");
    const last = items[items.length - 1];
    // Не округляем время до миллисекунд при преобразовании в Date.
    const query = new URLSearchParams({ beforePublishedAt: last.publishedAt, beforeId: last.id });
    try {
      const response = await fetch(`${url}?${query}`, { cache: "no-store", signal: request.signal });
      if (request.signal.aborted) return;
      if (response.status === 403 || response.status === 404) return refresh();
      const page: unknown = response.status === 200 ? await response.json() : null;
      if (request.signal.aborted) return;
      if (!isAuthorPage(page) || page.items.some(next => items.some(item => item.id === next.id))) {
        return setState("failed");
      }
      focusId.current = page.items[0]?.id;
      setPage({ items: [...items, ...page.items], hasMore: page.hasMore });
      setState("ready");
    } catch {
      if (!request.signal.aborted) setState("failed");
    } finally {
      pending.current = null;
    }
  }

  return (
    <>
      <ol>
        {items.map(post => (
          <li key={post.id}>
            <Link href={`/posts/${post.id}`} dir="auto" ref={link => {
              if (link && post.id === focusId.current) {
                focusId.current = null;
                link.focus();
              }
            }}>{post.preview.trim() || "Открыть пост"}</Link>
            <p className="hint">
              {post.community && <><Link href={`/communities/${post.community.id}`}>{post.community.name}</Link> · </>}
              <time dateTime={post.publishedAt}>
                {new Date(post.publishedAt).toLocaleString("ru-RU", { dateStyle: "long", timeStyle: "short" })}
              </time>
            </p>
          </li>
        ))}
      </ol>
      {state === "failed" && <p role="alert" className="error">Не удалось загрузить предыдущие посты.</p>}
      {hasMore && (
        <button type="button" disabled={state === "loading"} onClick={loadMore}>
          {state === "loading" ? "Загружаем…" : state === "failed" ? "Попробовать ещё раз" : "Показать ещё"}
        </button>
      )}
    </>
  );
}
