"use client";

import { useOpenedPost } from "../../history/use-reading";
import { useHeaderAccount } from "../../header-account";
import { TagPreferences } from "../../tags/preferences";
import { PostTags } from "../../tags/post-tags";
import { validTags } from "../../tags/tag-key";
import { Vote, VoteProvider } from "../../voting/votes";
import { Button, Message } from "../../../components/ui/controls";
import { Initial, PostTime } from "../../../components/ui/reading";
import Link from "next/link";
import { usePostRead } from "../use-post-read";
import { hasContent, isUuid } from "../../api-values";
import { AuthorLink, authorLabel } from "../../author-link";
import { isCommunitySummary, type CommunitySummary } from "../../communities/community";
import { ReportButton, ReportProvider } from "../../moderation/report-form";
import { Comments, useCommentSession } from "./comments";

type Post = {
  id: string;
  text: string;
  tags?: string[];
  publishedAt: string;
  author: { userId: string; displayName: string };
  community: CommunitySummary | null;
};

function isPost(value: unknown, id: string): value is Post {
  return typeof value === "object" && value !== null &&
    "id" in value && isUuid(value.id) && value.id.toLowerCase() === id.toLowerCase() &&
    (!("tags" in value) || validTags(value.tags)) &&
    "text" in value && hasContent(value.text) &&
    "publishedAt" in value && typeof value.publishedAt === "string" && Number.isFinite(Date.parse(value.publishedAt)) &&
    "author" in value && typeof value.author === "object" && value.author !== null &&
    "userId" in value.author && isUuid(value.author.userId) &&
    "displayName" in value.author && typeof value.author.displayName === "string" && !!value.author.displayName &&
    "community" in value && (value.community === null || isCommunitySummary(value.community));
}

export function PostPanel({ id }: { id: string }) {
  const { result, refresh } = usePostRead(`/api/posts/${id}`, id, isPost);
  const session = useCommentSession();
  useHeaderAccount(session.state === "signedIn");
  const hidden = typeof result === "string";
  useOpenedPost(hidden ? undefined : session.openingUserId, id);

  if (result === "missing") return <h1>Пост недоступен</h1>;

  return (
    <VoteProvider key={id}>
      <ReportProvider userId={!hidden && session.state === "signedIn" ? session.userId : undefined}>
        {result === "loading" ? <Message>Загружаем пост…</Message> : result === "failed" ? (
          <>
            <Message kind="error">Не удалось загрузить пост.</Message>
            <Button variant="secondary" onClick={refresh}>Попробовать ещё раз</Button>
          </>
        ) : <PostContent result={result} viewerId={session.state === "signedIn" ? session.userId : undefined} />}
        {/* Пока доступ не подтверждён, сохраняем черновик и незавершённую отправку в скрытой форме. */}
        <Comments postId={id} hidden={hidden} refreshPost={refresh} session={session} />
      </ReportProvider>
    </VoteProvider>
  );
}

function PostContent({ result, viewerId }: { result: Post; viewerId?: string }) {
  return (
    <>
      <header className="post-meta">
        <h1>{result.community
          ? <Link href={`/communities/${result.community.id}`}>{result.community.name}</Link>
          : "Пост без сообщества"}</h1>
        <div className="byline">
          <Initial name={authorLabel(result.author.displayName)} />
          <div>
            <AuthorLink {...result.author} />
            <PostTime value={result.publishedAt} />
          </div>
        </div>
      </header>
      <p className="post-text reading-text" dir="auto">{result.text}</p>
      {viewerId && result.tags?.length
        ? <TagPreferences key={viewerId} viewerId={viewerId}><PostTags tags={result.tags} /></TagPreferences>
        : <PostTags tags={result.tags} />}
      <div className="comment-actions">
        <Vote id={result.id} />
        <ReportButton targetType="post" targetId={result.id} />
      </div>
    </>
  );
}
