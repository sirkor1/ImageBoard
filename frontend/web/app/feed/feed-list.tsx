"use client";

import { accountChanges, onSessionChange } from "../account-changes";
import { IgnoreButton, TagPreferences } from "../tags/preferences";
import { isTagKey } from "../tags/tag-key";
import { PostTags } from "../tags/post-tags";
import { Vote, useVoteStore } from "../voting/votes";
import { Button, Message } from "../../components/ui/controls";
import { Initial, PostTime, PreviewLink } from "../../components/ui/reading";
import { memo, useCallback, useEffect } from "react";
import Link from "next/link";
import { hasContent, isUuid } from "../api-values";
import { AuthorLink, authorLabel } from "../author-link";
import { isPreview, parsePostPage, usePostPages, type PostPage, type Preview } from "../posts/use-post-pages";

type FeedItem = Preview & { author: { userId: string; displayName: string } };

function isFeedItem(item: unknown): item is FeedItem {
  return isPreview(item) && "author" in item && typeof item.author === "object" && item.author !== null &&
    "userId" in item.author && isUuid(item.author.userId) &&
    "displayName" in item.author && typeof item.author.displayName === "string" && item.author.displayName.length > 0;
}

function parseFeed(value: unknown, topic: boolean): PostPage<FeedItem> | null {
  if (typeof value !== "object" || !value || !("nextCursor" in value) ||
    !("items" in value) || !Array.isArray(value.items) || !value.items.every(isFeedItem)) return null;

  const tag = "tag" in value && isTagKey(value.tag) ? value.tag : undefined;
  if (topic !== !!tag) return null;
  const cursor = value.nextCursor;
  if (cursor === null) return { items: value.items, next: null, tag };
  if (typeof cursor !== "string" || !/^[A-Za-z0-9_-]+$/.test(cursor)) return null;
  return { items: value.items, next: `?cursor=${cursor}`, tag };
}

const FeedRow = memo(function FeedRow({ post, linkProps, inCommunity }: {
  post: FeedItem;
  inCommunity: boolean;
  linkProps: ReturnType<typeof usePostPages<FeedItem>>["linkProps"];
}) {
  return (
    <li>
      <article>
        <header className="byline">
          <Initial name={authorLabel(post.author.displayName)} />
          <div>
            <AuthorLink {...post.author} {...linkProps(post.id, "author")} />
            {!inCommunity && post.community && <> · <Link href={`/communities/${post.community.id}`}
              {...linkProps(post.id, "community")}>{post.community.name}</Link></>}
            <PostTime value={post.publishedAt} />
          </div>
        </header>
        <PreviewLink href={`/posts/${post.id}`} {...linkProps(post.id)}
          preview={hasContent(post.preview) ? post.preview.trim() : ""} />
        <PostTags tags={post.tags} />
        <Vote id={post.id} />
      </article>
    </li>
  );
});

export function FeedList({ url, communityId, tag, confirmed = true }: {
  url: string; tag?: string; communityId?: string; confirmed?: boolean;
}) {
  const votes = useVoteStore("post");
  const parse = useCallback((value: unknown) => {
    if (!communityId) return parseFeed(value, !!tag);
    return parsePostPage(value, (item): item is FeedItem =>
      isFeedItem(item) && item.community?.id.toLowerCase() === communityId.toLowerCase());
  }, [communityId, tag]);
  const { page, state, section, loadingHeight, linkProps, atEnd, endRef, restart, loadMore } =
    usePostPages(url, parse);
  useEffect(() => {
    if (tag) return;
    const unsubscribe = onSessionChange(restart);
    function changed(event: MessageEvent) {
      if (event.data === "ignored-tags") restart();
    }
    accountChanges?.addEventListener("message", changed);
    return () => {
      unsubscribe();
      accountChanges?.removeEventListener("message", changed);
    };
  }, [restart, tag]);

  if (!confirmed) return null;
  const showPosts = state !== "loading" && state !== "failed" && state !== "missing";

  function restartFeed() {
    votes.resetSummaries();
    restart();
  }

  const list = (
    <ol className="entries">
      {page.items.map(post => <FeedRow key={post.id} post={post} linkProps={linkProps} inCommunity={!!communityId} />)}
    </ol>
  );
  return (
    <section ref={section} tabIndex={-1} aria-label={communityId ? "Посты сообщества" : "Публикации"}
      style={state === "loading" ? { minHeight: loadingHeight } : undefined}>
      {tag && (
        <div className="feed-heading">
          <h1><bdi>#{page.tag ?? tag}</bdi></h1>
          {page.tag && <IgnoreButton tag={page.tag} />}
        </div>
      )}
      {communityId && <h2>Посты сообщества</h2>}
      {state === "loading" && <Message>Загружаем ленту…</Message>}
      {(state === "failed" || state === "missing") && (
        <>
          <Message kind="error">{state === "missing" ? "Лента недоступна." : "Не удалось загрузить ленту."}</Message>
          <Button variant="secondary" onClick={restartFeed}>Попробовать ещё раз</Button>
        </>
      )}
      {showPosts && (page.items.length === 0
        ? <Message kind="empty">{tag ? "Постов с этим тегом пока нет" : "Здесь пока нет постов."}</Message>
        : !tag && page.items.some(post => post.tags?.length)
          ? <TagPreferences onSaved={restartFeed}>{list}</TagPreferences>
          : list)}
      {state === "appendFailed" && <Message kind="error">Не удалось загрузить предыдущие посты.</Message>}
      {state === "invalidCursor" && (
        <>
          <Message kind="error">Продолжение ленты недоступно. Обновите список.</Message>
          <Button variant="secondary" onClick={restartFeed}>Обновить ленту</Button>
        </>
      )}
      {showPosts && state !== "invalidCursor" && page.next && (
        <Button variant="secondary" pending={state === "appending"} onClick={loadMore}>
          {state === "appending" ? "Загружаем…" : state === "appendFailed" ? "Попробовать ещё раз" : "Показать ещё"}
        </Button>
      )}
      {atEnd && (
        <p className="hint" role="status" tabIndex={-1} ref={endRef}>Конец ленты</p>
      )}
    </section>
  );
}
