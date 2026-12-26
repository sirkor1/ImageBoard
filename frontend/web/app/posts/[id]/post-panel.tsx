"use client";

import Link from "next/link";
import { usePostRead } from "../use-post-read";
import { hasContent, isUuid } from "../../api-values";
import { AuthorLink } from "../../author-link";
import { isCommunitySummary, type CommunitySummary } from "../../communities/community";
import { Comments } from "./comments";

type Post = {
  id: string;
  text: string;
  publishedAt: string;
  author: { userId: string; displayName: string };
  community: CommunitySummary | null;
};

function isPost(value: unknown, id: string): value is Post {
  return typeof value === "object" && value !== null &&
    "id" in value && isUuid(value.id) && value.id.toLowerCase() === id.toLowerCase() &&
    "text" in value && hasContent(value.text) &&
    "publishedAt" in value && typeof value.publishedAt === "string" && Number.isFinite(Date.parse(value.publishedAt)) &&
    "author" in value && typeof value.author === "object" && value.author !== null &&
    "userId" in value.author && isUuid(value.author.userId) &&
    "displayName" in value.author && typeof value.author.displayName === "string" && !!value.author.displayName &&
    "community" in value && (value.community === null || isCommunitySummary(value.community));
}

export function PostPanel({ id }: { id: string }) {
  const { result, refresh } = usePostRead(`/api/posts/${id}`, id, isPost);

  if (result === "missing") return <h1>Пост недоступен</h1>;

  return (
    <>
      {result === "loading" ? <p role="status">Загружаем пост…</p> : result === "failed" ? (
        <>
          <p role="alert" className="error">Не удалось загрузить пост.</p>
          <button type="button" onClick={refresh}>Попробовать ещё раз</button>
        </>
      ) : <PostContent result={result} />}
      {/* Пока доступ не подтверждён, сохраняем черновик и незавершённую отправку в скрытой форме. */}
      <Comments postId={id} hidden={typeof result === "string"} refreshPost={refresh} />
    </>
  );
}

function PostContent({ result }: { result: Post }) {
  return (
    <>
      <header className="post-meta">
        <h1>{result.community
          ? <Link href={`/communities/${result.community.id}`}>{result.community.name}</Link>
          : "Пост без сообщества"}</h1>
        <time dateTime={result.publishedAt}>
          {new Date(result.publishedAt).toLocaleString("ru-RU", { dateStyle: "long", timeStyle: "short" })}
        </time>
        <span>Автор · <AuthorLink {...result.author} /></span>
      </header>
      <p className="post-text" dir="auto">{result.text}</p>
    </>
  );
}
