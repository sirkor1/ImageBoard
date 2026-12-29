"use client";

import { useCardHistory } from "../history/use-reading";
import { useHeaderAccount } from "../header-account";
import { useSession } from "../use-session";
import { accountChanges, onSessionChange } from "../account-changes";
import { IgnoreButton, TagPreferences, usePreferences } from "../tags/preferences";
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

const FeedRow = memo(function FeedRow({ post, linkProps, inCommunity, register }: {
  post: FeedItem;
  register: ReturnType<typeof useCardHistory>;
  inCommunity: boolean;
  linkProps: ReturnType<typeof usePostPages<FeedItem>>["linkProps"];
}) {
  return (
    <li>
      <article data-reading-id={post.id} ref={register}>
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

type ListProps = { url: string; tag?: string; communityId?: string; confirmed?: boolean };

export function FeedList(props: ListProps) {
  return <Entries {...props} />;
}

export function ReadingHistory() {
  const { session, refresh } = useSession();
  if (session === "loading") return <Message>Проверяем сессию…</Message>;
  if (session === "failed") return (
    <>
      <Message kind="error">Не удалось проверить сессию.</Message>
      <Button variant="secondary" onClick={refresh}>Попробовать ещё раз</Button>
    </>
  );
  if (!session) return <Message>Чтобы открыть историю, войдите в аккаунт. <Link href="/login">Войти</Link></Message>;
  return <Entries key={session.userId} url="/api/reading-history" owner={session.userId} refresh={refresh} />;
}

function Entries({ url, communityId, tag, confirmed = true, owner, refresh }: ListProps & {
  owner?: string; refresh?: () => void;
}) {
  const votes = useVoteStore("post");
  const parse = useCallback((value: unknown) => {
    if (!communityId) return parseFeed(value, !!tag);
    return parsePostPage(value, (item): item is FeedItem =>
      isFeedItem(item) && item.community?.id.toLowerCase() === communityId.toLowerCase(), true);
  }, [communityId, tag]);
  const { page, state, section, loadingHeight, linkProps, atEnd, endRef, restart, loadMore } =
    usePostPages(url, parse, owner, !owner && !tag);
  const showPosts = confirmed && state !== "loading" && state !== "failed" && state !== "missing" &&
    state !== "sessionChanged";
  const preferences = usePreferences();
  const { session, signal } = useSession(!owner && !tag && showPosts && page.readerId === undefined);
  const sessionId = tag ? preferences?.viewerId :
    typeof session === "object" && !signal?.aborted ? session?.userId ?? null : undefined;
  const viewerId = page.readerId === undefined ? sessionId : page.readerId;
  useHeaderAccount(!tag && (owner ? state !== "sessionChanged" : showPosts && !!viewerId));
  const register = useCardHistory(showPosts && !owner ? viewerId ?? undefined : undefined);
  useEffect(() => {
    if (tag || owner) return;
    const unsubscribe = onSessionChange(restart);
    function changed(event: MessageEvent) {
      if (event.data === "ignored-tags") restart();
    }
    accountChanges?.addEventListener("message", changed);
    return () => {
      unsubscribe();
      accountChanges?.removeEventListener("message", changed);
    };
  }, [restart, tag, owner]);

  if (!confirmed) return null;
  if (state === "sessionChanged") return (
    <>
      <Message>Сессия изменилась.</Message>
      <Button variant="secondary" onClick={owner ? refresh : restart}>Проверить аккаунт</Button>
    </>
  );
  const historyLink = viewerId && !tag ? <Link href="/history">Просмотренное</Link> : null;

  function restartFeed() {
    votes.resetSummaries();
    restart();
  }

  const list = (
    <ol className="entries">
      {page.items.map(post => <FeedRow key={post.id} post={post} linkProps={linkProps}
        inCommunity={!!communityId} register={register} />)}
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
      {state === "loading" && <Message>{owner ? "Загружаем историю…" : "Загружаем ленту…"}</Message>}
      {(state === "failed" || state === "missing") && (
        <>
          <Message kind="error">{owner ? "Не удалось загрузить историю." :
            state === "missing" ? "Лента недоступна." : "Не удалось загрузить ленту."}</Message>
          <Button variant="secondary" onClick={restartFeed}>Попробовать ещё раз</Button>
        </>
      )}
      {showPosts && (page.items.length === 0
        ? page.next ? <Message>В этой части ленты нет новых постов. Можно продолжить поиск.</Message>
          : historyLink ? <><Message kind="empty">Новых публикаций нет</Message>{historyLink}</>
          : <Message kind="empty">{owner ? "За последние 30 дней нет просмотренных постов." :
            tag ? "Постов с этим тегом пока нет" : "Здесь пока нет постов."}</Message>
        : !owner && !tag
          ? <TagPreferences viewerId={page.items.some(post => post.tags?.length) ? viewerId ?? null : null}
              onSaved={restartFeed}>{list}</TagPreferences>
          : list)}
      {state === "appendFailed" && <Message kind="error">Не удалось загрузить предыдущие посты.</Message>}
      {state === "invalidCursor" && (
        <>
          <Message kind="error">{owner ? "Продолжение истории недоступно. Обновите список." :
            "Продолжение ленты недоступно. Обновите список."}</Message>
          <Button variant="secondary" onClick={restartFeed}>{owner ? "Обновить историю" : "Обновить ленту"}</Button>
        </>
      )}
      {showPosts && state !== "invalidCursor" && page.next && (
        <Button variant="secondary" pending={state === "appending"} onClick={loadMore}>
          {state === "appending" ? "Загружаем…" : state === "appendFailed" ? "Попробовать ещё раз" : "Показать ещё"}
        </Button>
      )}
      {showPosts && atEnd && (
        <>
          <p className="hint" role="status" tabIndex={-1} ref={endRef}>{owner ? "Конец истории" : "Конец ленты"}</p>
          {historyLink}
        </>
      )}
    </section>
  );
}
