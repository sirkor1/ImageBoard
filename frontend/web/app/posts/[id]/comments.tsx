"use client";

import { Button, Field, Message } from "../../../components/ui/controls";
import { AccountLinks, useGuestPrompt } from "../../guest-access";
import { useCallback, useEffect, useImperativeHandle, useRef, useState, type FormEvent, type Ref } from "react";
import { invalidateSession, onSessionChange } from "../../account-changes";
import { synchronizeTime } from "../../server-time";
import { hasContent, isUuid } from "../../api-values";
import { authorLabel } from "../../author-link";
import { useVoteStore } from "../../voting/votes";
import { useRefreshOnRestore } from "../use-post-read";
import { createdCommentId, isComment, type Comment } from "./comment-data";
import { useCommentPages } from "./use-comment-pages";
import { CommentList } from "./comment-list";

const limit = 2000;
const unconfirmed = "Не удалось подтвердить отправку. Проверьте обсуждение перед повтором.";
const deletionUnknown = "Не удалось подтвердить удаление. Обнови страницу, чтобы проверить результат.";
const reasonUnknown = "Не удалось уточнить причину удаления. Обнови страницу, чтобы проверить результат.";

type Session = "loading" | "guest" | "failed" | "signedIn";

export function useCommentSession() {
  const [userId, setUserId] = useState<string>();
  const [state, setState] = useState<Session>("loading");
  const [attempt, setAttempt] = useState(0);
  const refresh = useCallback(() => {
    setState("loading");
    setAttempt(value => value + 1);
  }, []);

  useRefreshOnRestore(refresh);
  useEffect(() => onSessionChange(refresh), [refresh]);

  useEffect(() => {
    const request = new AbortController();
    async function read() {
      try {
        const response = await fetch("/api/identity/session", { cache: "no-store", signal: request.signal });
        if (!request.signal.aborted && response.ok) synchronizeTime(response.headers.get("X-Server-Time"));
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

  // Ключ PostPanel меняется при переходе к другому посту. Обновление сессии не является открытием.
  const openingUserId = attempt === 0 && state === "signedIn" ? userId : undefined;
  return { userId, state, refresh, openingUserId };
}

type CommentsProps = {
  postId: string;
  hidden: boolean;
  refreshPost: () => void;
  session: ReturnType<typeof useCommentSession>;
};

function commentIdFromHash() {
  const { hash } = window.location;
  const id = hash.slice("#comment-".length);
  return hash.startsWith("#comment-") && isUuid(id) ? id : undefined;
}

export function Comments({ postId, hidden, refreshPost, session }: CommentsProps) {
  const url = `/api/posts/${postId}/comments`;
  const { result, levels, byId, load, refresh, saved, markDeleted, target, focus, onHandled, failedTarget } = useCommentPages(url);
  const ratings = useVoteStore("comment");
  useEffect(() => {
    const ids = new Set<string>();
    for (const item of byId?.values() ?? []) {
      if (item.status === "Active") ids.add(item.id.toLowerCase());
    }
    ratings.setLoadedComments(ids);
  }, [byId, ratings]);

  const [accountChanged, setAccountChanged] = useState(false);

  // Отказ POST может относиться только к родителю. Перепроверяем пост после отказа чтения всего обсуждения.
  useEffect(() => {
    if (result === "missing") refreshPost();
  }, [result, refreshPost]);

  const form = useRef<FormHandle>(null);
  const prompt = useGuestPrompt();
  const guest = session.state === "guest";
  const choose = useCallback((id: string) => {
    if (guest) prompt({ action: "ответить", triggerId: `reply-${id}` });
    else form.current?.choose(id);
  }, [guest, prompt]);
  const [pending, setPending] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState("");
  const removal = useRef<AbortController | null>(null);
  const userId = session.state === "signedIn" ? session.userId : undefined;

  useEffect(() => () => removal.current?.abort(), []);
  const remove = useCallback(async (item: Comment) => {
    if (removal.current || item.author.userId !== userId || item.status !== "Active") return;
    if (!window.confirm("Удалить комментарий? Восстановить текст не получится. Ответы останутся.")) return;
    const request = new AbortController();
    removal.current = request;
    setDeleteError("");
    setDeleting(true);
    let confirmed = false;
    const target = url + "/" + item.id;
    try {
      const response = await fetch(target, {
        method: "DELETE", headers: { "X-Expected-User-Id": userId }, signal: request.signal,
      });
      if (request.signal.aborted) return;
      if (response.status === 204) {
        confirmed = true;
        markDeleted({ ...item, status: "DeletedByAuthor" });
        focus(item.id);
        // Повторный DELETE сохраняет исходную причину, в том числе модераторскую.
        const check = await fetch(target, { cache: "no-store", signal: request.signal });
        if (check.status === 403 || check.status === 404) return refresh();
        const current: unknown = check.status === 200 ? await check.json() : null;
        if (request.signal.aborted) return;
        if (isComment(current) && current.id === item.id && current.parentId === item.parentId &&
          current.status !== "Active") markDeleted(current);
        else setDeleteError(reasonUnknown);
      } else if (response.status === 401 || response.status === 409) {
        setDeleteError(response.status === 409 ? "Аккаунт изменился. Комментарий не удалён."
          : "Сессия завершена. Войди снова, чтобы удалить комментарий.");
        invalidateSession();
      } else if (response.status === 403 || response.status === 404) {
        setDeleteError("Пост или комментарий недоступен.");
        refresh();
      } else {
        setDeleteError(deletionUnknown);
      }
    } catch {
      if (!request.signal.aborted) setDeleteError(confirmed ? reasonUnknown : deletionUnknown);
    } finally {
      removal.current = null;
      if (!request.signal.aborted) setDeleting(false);
    }
  }, [url, userId, refresh, markDeleted, focus]);

  useEffect(() => {
    function followHash() {
      focus(commentIdFromHash());
    }
    followHash();
    window.addEventListener("hashchange", followHash);
    return () => window.removeEventListener("hashchange", followHash);
  }, [focus]);

  return (
    <section className="comments" aria-labelledby="discussion" hidden={hidden}
      aria-describedby={byId ? "comments-count" : undefined}
      onInput={accountChanged ? () => setAccountChanged(false) : undefined}
      onClick={event => {
        // App Router сохраняет маршрут в записи, созданной через публичный History API.
        const link = event.target instanceof Element ? event.target.closest("a") : null;
        if (link?.hash.startsWith("#comment-") && event.button === 0 && !event.defaultPrevented &&
          !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
          event.preventDefault();
          if (link.hash !== window.location.hash) window.history.pushState(null, "", link.hash);
          focus(link.hash.slice("#comment-".length));
        }
      }}>
      <h2 id="discussion">Комментарии{byId && <span id="comments-count" aria-hidden="true">Загружено {byId.size}</span>}</h2>
      {result === "loading" && <Message>Загружаем комментарии…</Message>}
      {result === "missing" && <Message kind="error">Обсуждение недоступно.</Message>}
      {result === "failed" && (
        <>
          <Message kind="error">Не удалось загрузить комментарии.</Message>
          <Button variant="secondary" onClick={refresh}>Повторить загрузку</Button>
        </>
      )}
      {levels && byId && (
        <fieldset className="comment-list" disabled={pending || deleting}>
          <CommentList levels={levels} byId={byId} userId={userId} guest={guest} choose={choose} load={load} remove={remove}
            target={hidden ? undefined : target} onHandled={onHandled} />
        </fieldset>
      )}
      {failedTarget && byId && (
        <>
          <Message kind="error">Не удалось открыть комментарий по ссылке.</Message>
          <Button variant="secondary" onClick={() => focus(failedTarget)}>Повторить переход</Button>
        </>
      )}
      {deleteError && <Message kind="error">{deleteError}</Message>}
      {accountChanged && <Message kind="error">Аккаунт изменился. Комментарий не отправлен.</Message>}
      <CommentForm key={session.userId} ref={form} url={url} byId={byId} session={session}
        focus={focus}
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
  focus: (id: string) => void;
  onAccountChanged: () => void;
  refresh: () => void;
  saved: (value: Comment | undefined, parent: Comment | null, id?: string) => void;
  pending: boolean;
  setPending: (pending: boolean) => void;
};

function CommentForm({ ref, url, byId, session, focus, onAccountChanged, refresh, saved, pending, setPending }: FormProps) {
  const [text, setText] = useState("");
  const [parentId, setParentId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  const submission = useRef<AbortController | null>(null);
  const signedIn = session.state === "signedIn";
  const hasDraft = text.length > 0;

  useRefreshOnRestore(useCallback(() => {
    if (pending) return;
    // При возврате из кеша истории неизменный якорь не вызывает hashchange.
    const target = parentId ?? (hasDraft ? undefined : commentIdFromHash());
    if (target) focus(target);
  }, [focus, parentId, hasDraft, pending]));

  useEffect(() => () => {
    submission.current?.abort();
    setPending(false);
  }, [setPending]);
  useImperativeHandle(ref, () => ({ choose }), []);

  const receipt = confirmation && <Message>{confirmation}</Message>;
  if (!byId) return receipt;
  const target = parentId ? byId.get(parentId) : null;

  function choose(id: string | null) {
    setParentId(id);
    setConfirmation("");
    setError("");
    input.current?.focus();
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!signedIn || !session.userId || pending || (parentId && !target?.canReply)) return;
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
        const valid = isComment(body) && body.parentId === parentId && body.author.userId === session.userId &&
          body.depth === (target ? target.depth + 1 : 0);
        saved(valid ? body : undefined, target ?? null, id);
      } else if (response.status === 409) {
        onAccountChanged();
        invalidateSession();
      } else if (response.status === 401) {
        setError("Сессия завершена. Войдите снова, чтобы отправить комментарий.");
        invalidateSession();
      } else if (response.status === 403 || response.status === 404) {
        setError("Пост или исходный комментарий больше недоступен.");
        refresh();
      } else if (response.status === 400) {
        const problem = await response.json().catch(() => null);
        setError(problem?.errors?.parentId ? "Достигнут предел вложенности. Выбери другой комментарий."
          : "Проверьте текст комментария.");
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
      {session.state === "guest" && (
        <>
          <p>Чтобы оставить комментарий, нужен аккаунт.</p>
          <AccountLinks />
        </>
      )}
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
            <Button type="submit" pending={pending} disabled={!!parentId && !target?.canReply}>
              {pending ? "Отправляем…" : parentId ? "Отправить ответ" : "Отправить комментарий"}
            </Button>
          </div>
        </form>
      )}
    </>
  );
}
