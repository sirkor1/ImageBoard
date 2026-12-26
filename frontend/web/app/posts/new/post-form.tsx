"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { accountChanges } from "../../account-changes";
import { createdId, hasContent } from "../../api-values";
import { isCommunitySummary, type CommunitySummary } from "../../communities/community";

type Choices = CommunitySummary[] | "loading" | "guest" | "failed";
type ErrorCode = "invalid" | "session" | "denied" | "failed" | "missingId";
const limit = 10_000;

export function PostForm({ initialId }: { initialId: string }) {
  const router = useRouter();
  const [choices, setChoices] = useState<Choices>("loading");
  const [attempt, setAttempt] = useState(0);
  const [communityId, setCommunityId] = useState(initialId);
  const [text, setText] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ErrorCode>();
  const locked = pending || error === "missingId";

  useEffect(() => {
    const request = new AbortController();
    async function readChoices() {
      try {
        const response = await fetch("/api/communities/publishable", { cache: "no-store", signal: request.signal });
        const body: unknown = response.status === 200 ? await response.json() : null;
        if (request.signal.aborted) return;
        if (response.status === 401) return setChoices("guest");
        setChoices(Array.isArray(body) && body.every(isCommunitySummary) ? body : "failed");
      } catch {
        if (!request.signal.aborted) setChoices("failed");
      }
    }

    void readChoices();
    return () => request.abort();
  }, [attempt]);

  const refresh = useCallback(() => {
    setError(undefined);
    setChoices("loading");
    setAttempt(value => value + 1);
  }, []);

  useEffect(() => {
    if (locked) return;
    accountChanges?.addEventListener("message", refresh);
    return () => accountChanges?.removeEventListener("message", refresh);
  }, [locked, refresh]);

  const selected = Array.isArray(choices) && choices.some(choice => choice.id === communityId);
  async function publish(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (locked || !selected || error === "denied" || error === "session") return;
    if (!hasContent(text) || text.length > limit) return setError("invalid");
    setPending(true);
    setError(undefined);
    try {
      const response = await fetch("/api/posts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ communityId, text }),
      });
      switch (response.status) {
        case 201: {
          const id = await createdId(response, "posts");
          if (id) {
            router.replace(`/posts/${id}`);
            return;
          }
          setError("missingId");
          break;
        }
        case 400: setError("invalid"); break;
        case 401: setError("session"); break;
        case 403: setError("denied"); break;
        default: setError("failed");
      }
    } catch {
      setError("failed");
    }
    setPending(false);
  }

  if (choices === "loading") return <p role="status">Загружаем сообщества…</p>;
  if (choices === "guest") return <p>Чтобы опубликовать пост, <Link href="/login">войдите в аккаунт</Link>.</p>;
  if (choices === "failed") {
    return (
      <>
        <p role="alert" className="error">Не удалось загрузить сообщества.</p>
        <button type="button" onClick={refresh}>Попробовать ещё раз</button>
      </>
    );
  }
  if (!choices.length) {
    return <p>Для публикации вступите в сообщество или <Link href="/communities/new">создайте своё</Link>.</p>;
  }

  return (
    <form method="post" onSubmit={publish} aria-busy={pending}>
      <div className="field">
        <label htmlFor="community">Сообщество</label>
        <select id="community" required disabled={locked} value={selected ? communityId : ""}
          onChange={event => { setCommunityId(event.target.value); setError(undefined); }}>
          <option value="" disabled>Выберите сообщество</option>
          {choices.map(choice => <option key={choice.id} value={choice.id}>{choice.name}</option>)}
        </select>
        {selected && <Link className="hint" href={`/communities/${communityId}`} target="_blank">Правила сообщества ↗</Link>}
        {!selected && communityId && <p className="hint">Публикация в выбранном сообществе недоступна. Выберите другое.</p>}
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
          {error === "denied" && "Вы больше не можете публиковать в этом сообществе. Проверьте участие или выберите другое."}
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
