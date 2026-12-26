"use client";

import Link from "next/link";
import { hasContent, isUuid } from "../../api-values";
import { AuthorLink, authorLabel } from "../../author-link";
import { isPreview, usePostPages, type PostPage, type Preview } from "../../posts/use-post-pages";

type FeedItem = Preview & { author: { userId: string; displayName: string } };

function isFeedItem(item: unknown): item is FeedItem {
  return isPreview(item) && "author" in item && typeof item.author === "object" && item.author !== null &&
    "userId" in item.author && isUuid(item.author.userId) &&
    "displayName" in item.author && typeof item.author.displayName === "string" && item.author.displayName.length > 0;
}

function parseFeed(value: unknown): PostPage<FeedItem> | null {
  if (typeof value !== "object" || !value || !("nextCursor" in value) ||
    !("items" in value) || !Array.isArray(value.items) || !value.items.every(isFeedItem)) return null;

  const cursor = value.nextCursor;
  if (cursor === null) return { items: value.items, next: null };
  if (typeof cursor !== "string" || !/^[A-Za-z0-9_-]+$/.test(cursor)) return null;
  return { items: value.items, next: `?cursor=${cursor}` };
}

export function FreshFeed() {
  const { page, state, section, loadingHeight, linkProps, atEnd, endRef, restart, loadMore } =
    usePostPages("/api/feed/fresh", parseFeed);
  const showPosts = state !== "loading" && state !== "failed" && state !== "missing";

  return (
    <section ref={section} aria-label="Публикации"
      style={state === "loading" ? { minHeight: loadingHeight } : undefined}>
      {state === "loading" && <p role="status">Загружаем ленту…</p>}
      {(state === "failed" || state === "missing") && (
        <>
          <p role="alert" className="error">{state === "missing" ? "Лента недоступна." : "Не удалось загрузить ленту."}</p>
          <button type="button" onClick={restart}>Попробовать ещё раз</button>
        </>
      )}
      {showPosts && (page.items.length === 0
        ? <p className="hint">Здесь пока нет постов.</p>
        : (
          <ol>
            {page.items.map(post => (
              <li key={post.id}>
                <article>
                  <header>
                    <span className="feed-initial" aria-hidden="true">{Array.from(authorLabel(post.author.displayName))[0]}</span>
                    <div>
                      <AuthorLink {...post.author} {...linkProps(post.id, "author")} />
                      {post.community && <> · <Link href={`/communities/${post.community.id}`}
                        {...linkProps(post.id, "community")}>{post.community.name}</Link></>}
                      <time dateTime={post.publishedAt}>
                        {new Date(post.publishedAt).toLocaleString("ru-RU", { dateStyle: "long", timeStyle: "short" })}
                      </time>
                    </div>
                  </header>
                  <Link className="feed-preview" dir="auto" href={`/posts/${post.id}`} {...linkProps(post.id)}>
                    {hasContent(post.preview) ? post.preview.trim() : "Открыть пост"}
                  </Link>
                </article>
              </li>
            ))}
          </ol>
        ))}
      {state === "appendFailed" && <p role="alert" className="error">Не удалось загрузить предыдущие посты.</p>}
      {state === "invalidCursor" && (
        <>
          <p role="alert" className="error">Продолжение ленты недоступно. Обновите список.</p>
          <button type="button" onClick={restart}>Обновить ленту</button>
        </>
      )}
      {showPosts && state !== "invalidCursor" && page.next && (
        <button type="button" disabled={state === "appending"} onClick={loadMore}>
          {state === "appending" ? "Загружаем…" : state === "appendFailed" ? "Попробовать ещё раз" : "Показать ещё"}
        </button>
      )}
      {atEnd && (
        <p className="hint" role="status" tabIndex={-1} ref={endRef}>Конец ленты</p>
      )}
    </section>
  );
}
