"use client";

import Link from "next/link";
import { hasContent } from "../api-values";
import { isPreview, usePostPages, type PostPage, type Preview } from "./use-post-pages";

function parseAuthorPage(value: unknown): PostPage<Preview> | null {
  if (typeof value !== "object" || !value ||
    !("hasMore" in value) || typeof value.hasMore !== "boolean" ||
    !("items" in value) || !Array.isArray(value.items) || !value.items.every(isPreview)) return null;

  if (!value.hasMore) return { items: value.items, next: null };
  const last = value.items.at(-1);
  if (!last) return null;
  // Преобразование в Date округлило бы время до миллисекунд.
  const query = new URLSearchParams({ beforePublishedAt: last.publishedAt, beforeId: last.id });
  return { items: value.items, next: `?${query}` };
}

export function AuthorPosts({ authorId }: { authorId: string }) {
  const url = `/api/posts/author/${encodeURIComponent(authorId)}`;
  const { page, state, section, loadingHeight, linkProps, atEnd, endRef, restart, loadMore } =
    usePostPages(url, parseAuthorPage);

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
          <button type="button" onClick={restart}>Обновить посты</button>
        </>
      )}
      {showPosts && (page.items.length === 0
        ? <p className="hint">Здесь пока нет постов.</p>
        : (
          <ol>
            {page.items.map(post => (
              <li key={post.id}>
                <Link href={`/posts/${post.id}`} dir="auto" {...linkProps(post.id)}>
                  {hasContent(post.preview) ? post.preview.trim() : "Открыть пост"}
                </Link>
                <p className="hint">
                  {post.community && <><Link href={`/communities/${post.community.id}`}
                    {...linkProps(post.id, "community")}>{post.community.name}</Link> · </>}
                  <time dateTime={post.publishedAt}>
                    {new Date(post.publishedAt).toLocaleString("ru-RU", { dateStyle: "long", timeStyle: "short" })}
                  </time>
                </p>
              </li>
            ))}
          </ol>
        ))}
      {state === "appendFailed" && <p role="alert" className="error">Не удалось загрузить предыдущие посты.</p>}
      {state === "invalidCursor" && <button type="button" onClick={restart}>Обновить посты</button>}
      {page.next && showPosts && state !== "invalidCursor" && (
        <button type="button" disabled={state === "appending"} onClick={loadMore}>
          {state === "appending" ? "Загружаем…" : state === "appendFailed" ? "Попробовать ещё раз" : "Показать ещё"}
        </button>
      )}
      {atEnd && (
        <p className="hint" role="status" tabIndex={-1} ref={endRef}>Конец списка</p>
      )}
    </section>
  );
}
