"use client";

import { Button, Field, Message } from "../../../components/ui/controls";
import Link from "next/link";
import { useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState, type FormEvent, type Ref } from "react";
import { accountChanges } from "../../account-changes";
import { hasContent, isUuid } from "../../api-values";
import { authorLabel } from "../../author-link";
import { usePostRead, useRefreshOnRestore } from "../use-post-read";
import { appendItem, createdCommentId, isComment, isDiscussion, type Comment } from "./comment-data";
import { CommentList } from "./comment-list";

const limit = 2000;
const unconfirmed = "Не удалось подтвердить отправку. Проверьте обсуждение перед повтором.";

type Session = "loading" | "guest" | "failed" | "signedIn";

function useCommentSession() {
  const [userId, setUserId] = useState<string>();
  const [state, setState] = useState<Session>("loading");
  const [attempt, setAttempt] = useState(0);
  const refresh = useCallback(() => {
    setState("loading");
    setAttempt(value => value + 1);
  }, []);

  useRefreshOnRestore(refresh);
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

type CommentsProps = { postId: string; hidden: boolean; refreshPost: () => void };

export function Comments({ postId, hidden, refreshPost }: CommentsProps) {
  const url = `/api/posts/${postId}/comments`;
  const { result, refresh, update } = usePostRead(url, postId, isDiscussion);
  const session = useCommentSession();
  const [accountChanged, setAccountChanged] = useState(false);

  // Отказ POST может относиться только к родителю. Перепроверяем пост после отказа чтения всего обсуждения.
  useEffect(() => {
    if (result === "missing") refreshPost();
  }, [result, refreshPost]);

  const items = Array.isArray(result) ? result : undefined;
  const byId = useMemo(() => items && new Map(items.map(item => [item.id, item])), [items]);
  const form = useRef<FormHandle>(null);
  const choose = useCallback((id: string) => form.current?.choose(id), []);
  const [pending, setPending] = useState(false);
  const [focusId, setFocusId] = useState<string>();
  const onFocused = useCallback(() => setFocusId(undefined), []);

  useEffect(() => {
    function followHash() {
      const id = window.location.hash.slice("#comment-".length);
      if (window.location.hash.startsWith("#comment-") && isUuid(id)) setFocusId(id);
    }
    followHash();
    window.addEventListener("hashchange", followHash);
    return () => window.removeEventListener("hashchange", followHash);
  }, []);

  function saved(value: unknown, parentId: string | null, id?: string) {
    if (isComment(value) && value.parentId === parentId && value.author.userId === session.userId) {
      update(current => appendItem(current, value));
    } else {
      update();
    }
    setFocusId(id);
  }

  return (
    <section className="comments" aria-labelledby="discussion" hidden={hidden}
      aria-describedby={Array.isArray(result) ? "comments-count" : undefined}
      onInput={accountChanged ? () => setAccountChanged(false) : undefined}
      onClick={event => {
        // App Router сохраняет маршрут в записи, созданной через публичный History API.
        const link = event.target instanceof Element ? event.target.closest("a") : null;
        if (link?.hash.startsWith("#comment-") && event.button === 0 && !event.defaultPrevented &&
          !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
          event.preventDefault();
          if (link.hash !== window.location.hash) window.history.pushState(null, "", link.hash);
          setFocusId(link.hash.slice("#comment-".length));
        }
      }}>
      <h2 id="discussion">Комментарии{Array.isArray(result) && <span id="comments-count" aria-hidden="true">{result.length}</span>}</h2>
      {result === "loading" && <Message>Загружаем комментарии…</Message>}
      {result === "missing" && <Message kind="error">Обсуждение недоступно.</Message>}
      {result === "failed" && (
        <>
          <Message kind="error">Не удалось загрузить комментарии.</Message>
          <Button variant="secondary" onClick={refresh}>Повторить загрузку</Button>
        </>
      )}
      {items && byId && (
        <fieldset className="comment-list" disabled={pending}>
          <CommentList items={items} byId={byId} signedIn={session.state === "signedIn"} choose={choose}
            focusId={hidden ? undefined : focusId} onFocused={onFocused} />
        </fieldset>
      )}
      {accountChanged && <Message kind="error">Аккаунт изменился. Комментарий не отправлен.</Message>}
      <CommentForm key={session.userId} ref={form} url={url} byId={byId} session={session}
        onAccountChanged={() => setAccountChanged(true)}
        refresh={refresh} saved={saved} pending={pending} setPending={setPending} />
    </section>
  );
}

type FormHandle = { choose: (id: string | null) => void };

type FormProps = {
  ref: Ref<FormHandle>;
  url: string;
  byId?: Map<string, Comment>;
  session: ReturnType<typeof useCommentSession>;
  onAccountChanged: () => void;
  refresh: () => void;
  saved: (value: unknown, parentId: string | null, id?: string) => void;
  pending: boolean;
  setPending: (pending: boolean) => void;
};

function CommentForm({ ref, url, byId, session, onAccountChanged, refresh, saved, pending, setPending }: FormProps) {
  const [text, setText] = useState("");
  const [parentId, setParentId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  const submission = useRef<AbortController | null>(null);
  const signedIn = session.state === "signedIn";

  useEffect(() => () => {
    submission.current?.abort();
    setPending(false);
  }, [setPending]);
  useImperativeHandle(ref, () => ({ choose }), []);

  const receipt = confirmation && <Message>{confirmation}</Message>;
  if (!byId) return receipt;
  const target = parentId && byId.get(parentId);

  function choose(id: string | null) {
    setParentId(id);
    setConfirmation("");
    setError("");
    input.current?.focus();
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!signedIn || !session.userId || pending || (parentId && !target)) return;
    if (!hasContent(text)) return setError("Проверьте текст комментария. Одних пробелов или невидимых знаков недостаточно.");
    if (text.length > limit) return setError("Проверьте текст комментария.");
    const request = new AbortController();
    submission.current = request;
    setPending(true);
    setConfirmation("");
    setError("");
    try {
      const response = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Expected-User-Id": session.userId },
        body: JSON.stringify({ text, parentId }),
        signal: request.signal,
      });
      if (request.signal.aborted) return;
      if (response.status === 201) {
        const body = await response.json().catch(() => null);
        if (request.signal.aborted) return;
        const id = createdCommentId(body, response);
        setConfirmation(parentId ? "Ответ сохранён." : "Комментарий сохранён.");
        setText("");
        setParentId(null);
        saved(body, parentId, id);
      } else if (response.status === 409) {
        onAccountChanged();
        session.refresh();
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
      {session.state === "loading" && <Message>Проверяем сессию…</Message>}
      {session.state === "guest" && <p><Link href="/login">Войдите</Link>, чтобы оставить комментарий.</p>}
      {session.state === "failed" && (
        <>
          <Message kind="error">Не удалось проверить сессию.</Message>
          <Button variant="secondary" onClick={session.refresh}>Проверить сессию</Button>
        </>
      )}
      {signedIn && (
        <form method="post" onSubmit={submit} aria-busy={pending}>
          {parentId && (
            <div className="reply-target field-footer">
              {target ? <a href={`#comment-${target.id}`}>Ответ · {authorLabel(target.author.displayName)}</a>
                : <span>Исходный комментарий недоступен.</span>}
              <Button variant="text" disabled={pending}
                onClick={() => choose(null)}>Отменить ответ</Button>
            </div>
          )}
          <Field as="textarea" label={parentId ? "Ваш ответ" : "Ваш комментарий"} id="comment-text"
            ref={input} rows={3} dir="auto" required maxLength={limit} disabled={pending}
            value={text} onChange={event => { setText(event.target.value); setError(""); setConfirmation(""); }}
            aria-describedby={error ? "comment-error" : undefined}
            hint={`${text.length} / ${limit}`} />
          {receipt}
          {error && <p id="comment-error" role="alert" className="error">{error}</p>}
          <div className="field-footer">
            <Button type="submit" pending={pending} disabled={!!parentId && !target}>
              {pending ? "Отправляем…" : parentId ? "Отправить ответ" : "Отправить комментарий"}
            </Button>
          </div>
        </form>
      )}
    </>
  );
}
