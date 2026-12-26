"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { accountChanges } from "../../account-changes";
import { hasContent, isUuid } from "../../api-values";
import { AuthorLink, authorLabel } from "../../author-link";
import { usePostRead, useRefreshOnReturn } from "../use-post-read";

type Comment = {
  id: string;
  parentId: string | null;
  text: string;
  createdAt: string;
  author: { userId: string; displayName: string };
};

const limit = 2000;
const unconfirmed = "Не удалось подтвердить отправку. Проверьте обсуждение перед повтором.";

function isDiscussion(value: unknown): value is Comment[] {
  if (!Array.isArray(value)) return false;
  const ids = new Set<string>();
  for (const item of value) {
    if (!isUuid(item?.id) || ids.has(item.id) || !hasContent(item.text) ||
      !isUuid(item.author?.userId) || typeof item.author.displayName !== "string" ||
      typeof item.createdAt !== "string" || !Number.isFinite(Date.parse(item.createdAt))) return false;
    ids.add(item.id);
  }
  return value.every(item => item.parentId === null || (item.parentId !== item.id && ids.has(item.parentId)));
}

type Session = "loading" | "guest" | "failed" | "signedIn";

function useCommentSession() {
  const [userId, setUserId] = useState<string>();
  const [state, setState] = useState<Session>("loading");
  const [attempt, setAttempt] = useState(0);
  const refresh = useCallback(() => {
    setState("loading");
    setAttempt(value => value + 1);
  }, []);

  useRefreshOnReturn(refresh);
  useEffect(() => {
    function changed(event: MessageEvent) {
      if (event.data === "session") refresh();
    }
    accountChanges?.addEventListener("message", changed);
    return () => accountChanges?.removeEventListener("message", changed);
  }, [refresh]);

  useEffect(() => {
    const request = new AbortController();
    async function read() {
      try {
        const response = await fetch("/api/identity/session", { cache: "no-store", signal: request.signal });
        const user = response.status === 200 ? await response.json() : null;
        if (request.signal.aborted) return;
        if (response.status === 401) {
          setUserId(undefined);
          setState("guest");
        } else if (isUuid(user?.userId)) {
          setUserId(user.userId);
          setState("signedIn");
        } else setState("failed");
      } catch {
        if (!request.signal.aborted) setState("failed");
      }
    }
    void read();
    return () => request.abort();
  }, [attempt]);

  return { userId, state, refresh };
}

export function Comments({ postId, loadingPost }: { postId: string; loadingPost: boolean }) {
  const url = `/api/posts/${postId}/comments`;
  const { result, refresh } = usePostRead(url, postId, isDiscussion);
  const session = useCommentSession();

  return (
    <section className="comments" aria-labelledby="discussion" hidden={loadingPost}>
      <h2 id="discussion">Комментарии{Array.isArray(result) && <span aria-hidden="true">{result.length}</span>}</h2>
      {result === "loading" && <p role="status">Загружаем комментарии…</p>}
      {result === "missing" && <p role="alert" className="error">Обсуждение недоступно.</p>}
      {result === "failed" && (
        <>
          <p role="alert" className="error">Не удалось загрузить комментарии.</p>
          <button type="button" onClick={refresh}>Повторить загрузку</button>
        </>
      )}
      <Discussion key={session.userId} url={url} items={Array.isArray(result) ? result : undefined}
        session={session} refresh={refresh} />
    </section>
  );
}

type DiscussionProps = {
  url: string;
  items?: Comment[];
  session: ReturnType<typeof useCommentSession>;
  refresh: () => void;
};

function Discussion({ url, items, session, refresh }: DiscussionProps) {
  const [text, setText] = useState("");
  const [parentId, setParentId] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [created, setCreated] = useState<string>();
  const input = useRef<HTMLTextAreaElement>(null);
  const submission = useRef<AbortController | null>(null);
  const signedIn = session.state === "signedIn";

  useEffect(() => () => submission.current?.abort(), []);
  useEffect(() => {
    if (created && items) {
      document.getElementById(`comment-${created}`)?.focus();
      setCreated(undefined);
    }
  }, [created, items]);

  if (!items) return null;
  const byId = new Map(items.map(item => [item.id, item]));
  const target = parentId && byId.get(parentId);

  function choose(id: string | null) {
    setParentId(id);
    setError("");
    input.current?.focus();
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!signedIn || pending || (parentId && !target)) return;
    if (!hasContent(text) || text.length > limit) return setError("Проверьте текст комментария.");
    const request = new AbortController();
    submission.current = request;
    setPending(true);
    setError("");
    try {
      const response = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, parentId }),
        signal: request.signal,
      });
      if (request.signal.aborted) return;
      if (response.status === 201) {
        const body = await response.json().catch(() => null);
        if (request.signal.aborted) return;
        setText("");
        setParentId(null);
        if (isUuid(body?.id)) setCreated(body.id);
        refresh();
      } else if (response.status === 401) {
        setError("Сессия завершена. Войдите снова, чтобы отправить комментарий.");
        session.refresh();
      } else if (response.status === 403 || response.status === 404) {
        setError("Пост или исходный комментарий больше недоступен.");
        refresh();
      } else if (response.status === 400) {
        setError("Проверьте текст комментария.");
      } else {
        setError(unconfirmed);
      }
    } catch {
      if (!request.signal.aborted) setError(unconfirmed);
    } finally {
      if (!request.signal.aborted) setPending(false);
    }
  }

  return (
    <>
      {items.length === 0 ? <p className="hint">Пока нет комментариев.</p> : (
        <ol>
          {items.map(item => {
            const parent = item.parentId && byId.get(item.parentId);
            return (
              <li key={item.id} id={`comment-${item.id}`} tabIndex={-1}>
                <div className="field-footer">
                  <AuthorLink {...item.author} />
                  <time className="hint" dateTime={item.createdAt}>
                    {new Date(item.createdAt).toLocaleString("ru-RU", { dateStyle: "medium", timeStyle: "short" })}
                  </time>
                </div>
                {parent && <a className="parent-link" href={`#comment-${parent.id}`}>
                  В ответ на комментарий · {authorLabel(parent.author.displayName)}
                </a>}
                <p dir="auto">{item.text}</p>
                {signedIn && <button className="secondary" type="button" disabled={pending}
                  onClick={() => choose(item.id)}>Ответить</button>}
              </li>
            );
          })}
        </ol>
      )}
      {session.state === "loading" && <p className="hint" role="status">Проверяем сессию…</p>}
      {session.state === "guest" && <p><Link href="/login">Войдите</Link>, чтобы оставить комментарий.</p>}
      {session.state === "failed" && (
        <>
          <p role="alert" className="error">Не удалось проверить сессию.</p>
          <button type="button" onClick={session.refresh}>Проверить сессию</button>
        </>
      )}
      {signedIn && (
        <form method="post" onSubmit={submit} aria-busy={pending}>
          {parentId && (
            <div className="reply-target field-footer">
              {target ? <a href={`#comment-${target.id}`}>Ответ · {authorLabel(target.author.displayName)}</a>
                : <span>Исходный комментарий недоступен.</span>}
              <button type="button" className="secondary" disabled={pending}
                onClick={() => choose(null)}>Отменить ответ</button>
            </div>
          )}
          <label htmlFor="comment-text">{parentId ? "Ваш ответ" : "Ваш комментарий"}</label>
          <textarea id="comment-text" ref={input} rows={3} required maxLength={limit} disabled={pending}
            value={text} onChange={event => { setText(event.target.value); setError(""); }} />
          {error && <p role="alert" className="error">{error}</p>}
          <div className="field-footer">
            <span className="hint">{text.length} / {limit}</span>
            <button type="submit" disabled={pending || (!!parentId && !target)}>
              {pending ? "Отправляем…" : parentId ? "Отправить ответ" : "Отправить комментарий"}
            </button>
          </div>
        </form>
      )}
    </>
  );
}
