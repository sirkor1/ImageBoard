"use client";

import { TagPreferences } from "../tags/preferences";
import { PostTags } from "../tags/post-tags";
import { Vote, VoteProvider } from "../voting/votes";
import { Button, Message } from "../../components/ui/controls";
import { PostTime, PreviewLink } from "../../components/ui/reading";
import { memo } from "react";
import Link from "next/link";
import { hasContent } from "../api-values";
import { isPreview, parsePostPage, usePostPages, type Preview } from "./use-post-pages";

function parseAuthorPage(value: unknown) {
  return parsePostPage(value, isPreview);
}

const AuthorRow = memo(function AuthorRow({ post, linkProps }: {
  post: Preview;
  linkProps: ReturnType<typeof usePostPages<Preview>>["linkProps"];
}) {
  return (
    <li>
      <PreviewLink href={`/posts/${post.id}`} {...linkProps(post.id)}
        preview={hasContent(post.preview) ? post.preview.trim() : ""} />
      <PostTags tags={post.tags} />
      <p className="hint">
        {post.community && <><Link href={`/communities/${post.community.id}`}
          {...linkProps(post.id, "community")}>{post.community.name}</Link> · </>}
        <PostTime value={post.publishedAt} />
      </p>
      <Vote id={post.id} />
    </li>
  );
});

export function AuthorPosts({ authorId, confirmed, viewerId }: {
  authorId: string; confirmed: boolean; viewerId?: string | null;
}) {
  const url = `/api/posts/author/${encodeURIComponent(authorId)}`;
  const { page, state, section, loadingHeight, linkProps, atEnd, endRef, restart, loadMore } =
    usePostPages(url, parseAuthorPage);

  if (!confirmed || state === "missing") return null;
  const showPosts = state !== "loading" && state !== "failed";
  const list = (
    <ol className="entries">
      {page.items.map(post => <AuthorRow key={post.id} post={post} linkProps={linkProps} />)}
    </ol>
  );
  return (
    <section ref={section} tabIndex={-1} className="author-posts" aria-labelledby="author-posts-title"
      style={state === "loading" ? { minHeight: loadingHeight } : undefined}>
      <h2 id="author-posts-title">Посты автора</h2>
      {state === "loading" && <Message>Загружаем посты…</Message>}
      {state === "failed" && (
        <>
          <Message kind="error">Не удалось загрузить посты.</Message>
          <Button variant="secondary" onClick={restart}>Обновить посты</Button>
        </>
      )}
      <VoteProvider viewerId={viewerId}>
        {showPosts && (page.items.length === 0
          ? <Message kind="empty">Здесь пока нет постов.</Message>
          : viewerId && page.items.some(post => post.tags?.length)
            ? <TagPreferences key={viewerId} viewerId={viewerId}>{list}</TagPreferences>
            : list)}
      </VoteProvider>
      {state === "appendFailed" && <Message kind="error">Не удалось загрузить предыдущие посты.</Message>}
      {state === "invalidCursor" && <Button variant="secondary" onClick={restart}>Обновить посты</Button>}
      {page.next && showPosts && state !== "invalidCursor" && (
        <Button variant="secondary" pending={state === "appending"} onClick={loadMore}>
          {state === "appending" ? "Загружаем…" : state === "appendFailed" ? "Попробовать ещё раз" : "Показать ещё"}
        </Button>
      )}
      {atEnd && (
        <p className="hint" role="status" tabIndex={-1} ref={endRef}>Конец списка</p>
      )}
    </section>
  );
}
