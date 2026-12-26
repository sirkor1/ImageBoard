"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { accountChanges } from "../../account-changes";
import { createdId, hasContent, isUuid } from "../../api-values";
import { isCommunitySummary, type CommunitySummary } from "../../communities/community";
import { useRefreshOnReturn } from "../use-post-read";

type Choices = CommunitySummary[] | "loading" | "guest" | "failed" | "sessionFailed";
type ErrorCode = "invalid" | "session" | "denied" | "failed" | "missingId";
const limit = 10_000;

export function PostForm({ initialId }: { initialId: string }) {
  const [userId, setUserId] = useState<string>();
  const [choices, setChoices] = useState<Choices>("loading");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const request = new AbortController();
    const options = { cache: "no-store", signal: request.signal } as const;
    function signedOut() {
      setUserId(undefined);
      setChoices("guest");
    }

    async function readChoices() {
      try {
        const session = await fetch("/api/identity/session", options);
        const user = session.status === 200 ? await session.json() : null;
        if (request.signal.aborted) return;
        if (session.status === 401) return signedOut();
        if (!isUuid(user?.userId)) return setChoices("sessionFailed");
        setUserId(user.userId);
      } catch {
        if (!request.signal.aborted) setChoices("sessionFailed");
        return;
      }

      try {
        const response = await fetch("/api/communities/publishable", options);
        const body: unknown = response.status === 200 ? await response.json() : null;
        if (request.signal.aborted) return;
        if (response.status === 401) return signedOut();
        setChoices(Array.isArray(body) && body.every(isCommunitySummary) ? body : "failed");
      } catch {
        if (!request.signal.aborted) setChoices("failed");
      }
    }

    void readChoices();
    return () => request.abort();
  }, [attempt]);

  const refresh = useCallback(() => {
    setChoices("loading");
    setAttempt(value => value + 1);
  }, []);

  useRefreshOnReturn(refresh);
  useEffect(() => {
    accountChanges?.addEventListener("message", refresh);
    return () => accountChanges?.removeEventListener("message", refresh);
  }, [refresh]);

  // Черновик живёт только в редакторе текущего пользователя. Сервер сам определяет автора по сессии.
  return <PostEditor key={userId} initialId={initialId} choices={choices} refresh={refresh} />;
}

function PostEditor({ initialId, choices, refresh }: { initialId: string; choices: Choices; refresh: () => void }) {
  const router = useRouter();
  const [destination, setDestination] = useState(isUuid(initialId) ? initialId.toLowerCase() : "");
  const [text, setText] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ErrorCode>();
  const locked = pending || error === "missingId";
  const submission = useRef<AbortController | null>(null);

  useEffect(() => () => submission.current?.abort(), []);
  useEffect(() => {
    if (choices === "loading") {
      setError(previous => previous === "session" || previous === "denied" ? undefined : previous);
    }
  }, [choices]);

  const selected = Array.isArray(choices) && choices.some(choice => choice.id === destination);
  const withoutCommunity = destination === "none";
  async function publish(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (locked || (!withoutCommunity && !selected) || error === "denied" || error === "session") return;
    if (!hasContent(text) || text.length > limit) return setError("invalid");
    const request = new AbortController();
    submission.current = request;
    setPending(true);
    setError(undefined);
    try {
      const response = await fetch("/api/posts", {
        method: "POST",
        signal: request.signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ communityId: withoutCommunity ? null : destination, text }),
      });
      switch (response.status) {
        case 201: {
          const id = await createdId(response, "posts");
          if (request.signal.aborted) return;
          if (id) {
            router.replace(`/posts/${id}`);
            return;
          }
          setError("missingId");
          break;
        }
        case 400: setError("invalid"); break;
        case 401: setError("session"); break;
        case 403: setError(withoutCommunity ? "failed" : "denied"); break;
        default: setError("failed");
      }
    } catch {
      if (request.signal.aborted) return;
      setError("failed");
    }
    setPending(false);
  }

  if (choices === "loading") return <p role="status">Загружаем сообщества…</p>;
  if (choices === "guest") return <p>Чтобы опубликовать пост, <Link href="/login">войдите в аккаунт</Link>.</p>;
  if (choices === "sessionFailed") return (
    <>
      <p className="error" role="alert">Не удалось проверить сессию.</p>
      <button type="button" onClick={refresh}>Проверить сессию</button>
    </>
  );

  return (
    <form method="post" onSubmit={publish} aria-busy={pending}>
      <div className="field">
        <label htmlFor="destination">Где опубликовать</label>
        <select id="destination" required disabled={locked} value={selected || withoutCommunity ? destination : ""}
          onChange={event => { setDestination(event.target.value); setError(undefined); }}>
          <option value="" disabled>Выберите место публикации</option>
          <option value="none">Без сообщества</option>
          {Array.isArray(choices) && choices.length > 0 && (
            <optgroup label="Сообщества">
              {choices.map(choice => <option key={choice.id} value={choice.id}>{choice.name}</option>)}
            </optgroup>
          )}
        </select>
        {selected && <Link className="hint" href={`/communities/${destination}`} target="_blank">Правила сообщества ↗</Link>}
        {choices === "failed" ? (
          <>
            <p role="alert" className="error">Не удалось загрузить сообщества. Можно опубликовать без сообщества.</p>
            <button type="button" disabled={locked} onClick={refresh}>Попробовать ещё раз</button>
          </>
        ) : !selected && !withoutCommunity && destination ? (
          <p className="hint">Публикация в выбранном сообществе недоступна. Выберите другое место.</p>
        ) : null}
        {(selected || withoutCommunity) && <p className="hint">Пост появится в вашем публичном профиле.</p>}
      </div>
      <div className="field">
        <label htmlFor="text">Текст поста</label>
        <textarea id="text" rows={9} required maxLength={limit} value={text} readOnly={locked}
          onChange={event => { setText(event.target.value); if (error === "invalid") setError(undefined); }}
          aria-invalid={error === "invalid"} aria-describedby="post-hint" />
        <div className="hint field-footer" id="post-hint">
          <span>Пост смогут прочитать все, у кого есть ссылка.</span>
          <span>{text.length} / {limit}</span>
        </div>
      </div>
      {error && (
        <p className="error" role="alert">
          {error === "invalid" && "Проверьте текст поста. Он не должен быть пустым."}
          {error === "session" && <>Сессия завершена. <Link href="/login" target="_blank">Войдите снова</Link>.</>}
          {error === "denied" && "Вы больше не можете публиковать в этом сообществе. Проверьте участие или выберите другое место."}
          {error === "failed" && "Не удалось подтвердить публикацию. Повторная отправка может создать копию."}
          {error === "missingId" && "Пост опубликован, но получить ссылку на него не удалось."}
        </p>
      )}
      {error === "denied" || error === "session"
        ? <button type="button" onClick={refresh}>Обновить список сообществ</button>
        : error !== "missingId" && (
          <button type="submit" disabled={pending}>{pending ? "Публикуем…" : "Опубликовать"}</button>
        )}
    </form>
  );
}
