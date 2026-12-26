"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { hasContent, isUuid } from "../../api-values";
import { AuthorLink } from "../../author-link";
import { isCommunitySummary, type CommunitySummary } from "../../communities/community";

type Post = {
  id: string;
  text: string;
  publishedAt: string;
  author: { userId: string; displayName: string };
  community: CommunitySummary;
};

function isPost(value: unknown, id: string): value is Post {
  return typeof value === "object" && value !== null &&
    "id" in value && isUuid(value.id) && value.id.toLowerCase() === id.toLowerCase() &&
    "text" in value && hasContent(value.text) &&
    "publishedAt" in value && typeof value.publishedAt === "string" && Number.isFinite(Date.parse(value.publishedAt)) &&
    "author" in value && typeof value.author === "object" && value.author !== null &&
    "userId" in value.author && isUuid(value.author.userId) &&
    "displayName" in value.author && typeof value.author.displayName === "string" && !!value.author.displayName &&
    "community" in value && isCommunitySummary(value.community);
}

export function PostPanel({ id }: { id: string }) {
  const [result, setResult] = useState<Post | "loading" | "missing" | "failed">("loading");
  const [attempt, setAttempt] = useState(0);
  const refresh = useCallback(() => {
    setResult("loading");
    setAttempt(value => value + 1);
  }, []);

  useEffect(() => {
    function onReturn() {
      if (document.visibilityState === "visible") refresh();
    }
    function onPageShow(event: PageTransitionEvent) {
      if (event.persisted) refresh();
    }
    document.addEventListener("visibilitychange", onReturn);
    window.addEventListener("pageshow", onPageShow);
    return () => {
      document.removeEventListener("visibilitychange", onReturn);
      window.removeEventListener("pageshow", onPageShow);
    };
  }, [refresh]);

  useEffect(() => {
    const request = new AbortController();
    async function read() {
      try {
        const response = await fetch(`/api/posts/${id}`, { cache: "no-store", signal: request.signal });
        const body: unknown = response.status === 200 ? await response.json() : null;
        if (request.signal.aborted) return;
        if (response.status === 404 || response.status === 403) return setResult("missing");
        setResult(isPost(body, id) ? body : "failed");
      } catch {
        if (!request.signal.aborted) setResult("failed");
      }
    }

    void read();
    return () => request.abort();
  }, [id, attempt]);

  if (result === "loading") return <p role="status">Загружаем пост…</p>;
  if (result === "missing") return <h1>Пост недоступен</h1>;
  if (result === "failed") {
    return (
      <>
        <p role="alert" className="error">Не удалось загрузить пост.</p>
        <button type="button" onClick={refresh}>Попробовать ещё раз</button>
      </>
    );
  }

  return (
    <>
      <header className="post-meta">
        <h1><Link href={`/communities/${result.community.id}`}>{result.community.name}</Link></h1>
        <time dateTime={result.publishedAt}>
          {new Date(result.publishedAt).toLocaleString("ru-RU", { dateStyle: "long", timeStyle: "short" })}
        </time>
        <span>Автор · <AuthorLink {...result.author} /></span>
      </header>
      <p className="post-text" dir="auto">{result.text}</p>
    </>
  );
}
