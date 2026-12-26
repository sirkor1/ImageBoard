"use client";

import Link from "next/link";
import { isUuid } from "../api-values";
import { usePostRead } from "./use-post-read";

type PersonalPost = { id: string; preview: string; publishedAt: string };

function isPersonalList(value: unknown): value is PersonalPost[] {
  return Array.isArray(value) && value.every(post =>
    isUuid(post?.id) && typeof post.preview === "string" &&
    typeof post.publishedAt === "string" && Number.isFinite(Date.parse(post.publishedAt)));
}

export function PersonalPosts({ authorId }: { authorId: string }) {
  const { result, refresh } = usePostRead(
    `/api/posts/personal/${encodeURIComponent(authorId)}`, authorId, isPersonalList);

  if (result === "missing") return null;
  return (
    <section className="personal-posts" aria-labelledby="personal-title">
      <h2 id="personal-title">Посты в профиле</h2>
      {result === "loading" && <p className="hint" role="status">Загружаем посты…</p>}
      {result === "failed" && (
        <>
          <p className="error">Не удалось загрузить посты.</p>
          <button type="button" onClick={refresh}>Обновить посты</button>
        </>
      )}
      {Array.isArray(result) && (result.length === 0
        ? <p className="hint">Здесь пока нет постов.</p>
        : (
          <ol>
            {result.map(post => (
              <li key={post.id}>
                <Link href={`/posts/${post.id}`} dir="auto">{post.preview.trim() || "Открыть пост"}</Link>
                <time dateTime={post.publishedAt} className="hint">
                  {new Date(post.publishedAt).toLocaleString("ru-RU", { dateStyle: "long", timeStyle: "short" })}
                </time>
              </li>
            ))}
          </ol>
        ))}
    </section>
  );
}
