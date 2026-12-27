"use client";

import { Button, Field, Message } from "../../../components/ui/controls";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { accountChanges } from "../../account-changes";
import { createdId, hasContent, isUuid } from "../../api-values";
import { isCommunitySummary, type CommunitySummary } from "../../communities/community";
import { useRefreshOnReturn } from "../use-post-read";

type Choices = CommunitySummary[] | "loading" | "pending" | "guest" | "failed" | "sessionFailed";
type ErrorCode = "invalid" | "session" | "denied" | "failed" | "missingId";
const limit = 10_000;

export function PostForm({ initialId }: { initialId: string }) {
  const [author, setAuthor] = useState<{ userId?: string; initialId: string }>({ initialId });
  const [choices, setChoices] = useState<Choices>("loading");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const request = new AbortController();
    const options = { cache: "no-store", signal: request.signal } as const;
    function signedOut() {
      setAuthor({ initialId: "" });
      setChoices("guest");
    }

    async function readChoices() {
      try {
        const session = await fetch("/api/identity/session", options);
        const user = session.status === 200 ? await session.json() : null;
        if (request.signal.aborted) return;
        if (session.status === 401) return signedOut();
        if (!isUuid(user?.userId)) return setChoices("sessionFailed");
        const userId = user.userId.toLowerCase();
        // Предвыбор из ссылки принадлежит только первому подтверждённому автору.
        setAuthor(previous => ({
          userId,
          initialId: previous.userId && previous.userId !== userId ? "" : previous.initialId,
        }));
        setChoices("pending");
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
  return <PostEditor key={author.userId} {...author} choices={choices} refresh={refresh} />;
}

function PostEditor({ userId, initialId, choices, refresh }: { userId?: string; initialId: string; choices: Choices; refresh: () => void }) {
  const router = useRouter();
  const [destination, setDestination] = useState(isUuid(initialId) ? initialId.toLowerCase() : "");
  const [text, setText] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ErrorCode>();
  const locked = pending || error === "missingId";
  const submission = useRef<AbortController | null>(null);

  useEffect(() => () => submission.current?.abort(), []);
  if (choices === "loading" && (error === "session" || error === "denied")) setError(undefined);

  const selected = Array.isArray(choices) ? choices.find(choice => choice.id === destination) : undefined;
  const withoutCommunity = destination === "none";
  async function publish(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!userId || locked || (!withoutCommunity && !selected) || error === "denied" || error === "session") return;
    if (!hasContent(text) || text.length > limit) return setError("invalid");
    const request = new AbortController();
    submission.current = request;
    setPending(true);
    setError(undefined);
    try {
      const response = await fetch("/api/posts", {
        method: "POST",
        signal: request.signal,
        headers: { "Content-Type": "application/json", "X-Expected-User-Id": userId },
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
        case 409: {
          const conflict = await response.json().catch(() => null);
          if (request.signal.aborted) return;
          if (conflict?.code === "account_changed") refresh();
          else setError("failed");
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

  if (choices === "loading") return <Message>Загружаем сообщества…</Message>;
  if (choices === "guest") return <p>Чтобы опубликовать пост, <Link href="/login">войдите в аккаунт</Link>.</p>;
  if (choices === "sessionFailed") return (
    <>
      <Message kind="error">Не удалось проверить сессию.</Message>
      <Button variant="secondary" onClick={refresh}>Проверить сессию</Button>
    </>
  );

  return (
    <form method="post" onSubmit={publish} aria-busy={pending}>
      <Field as="select" label="Где опубликовать" id="destination" required disabled={locked}
        value={selected || withoutCommunity ? destination : ""}
        onChange={event => { setDestination(event.target.value); setError(undefined); }}
        hint={selected || withoutCommunity ? "Пост увидят все в «Свежем» и в вашем профиле."
          : destination && Array.isArray(choices) ? "Публикация в выбранном сообществе недоступна. Выберите другое место." : undefined}>
        <option value="" disabled>Выберите место публикации</option>
        <option value="none">Без сообщества</option>
        {Array.isArray(choices) && choices.length > 0 && (
          <optgroup label="Сообщества">
            {choices.map(choice => <option key={choice.id} value={choice.id}>{choice.name}</option>)}
          </optgroup>
        )}
      </Field>
      {selected && (
        <Link href={`/communities/${destination}`} target="_blank">
          Правила сообщества «<bdi>{selected.name}</bdi>» ↗
        </Link>
      )}
      {choices === "pending" && <Message>Загружаем сообщества…</Message>}
      {choices === "failed" && (
        <>
          <Message kind="error">Не удалось загрузить сообщества. Можно опубликовать без сообщества.</Message>
          <Button variant="secondary" disabled={locked} onClick={refresh}>Попробовать ещё раз</Button>
        </>
      )}
      <Field as="textarea" label="Текст поста" id="text" rows={9} required maxLength={limit} value={text}
        readOnly={locked} dir="auto" aria-invalid={error === "invalid"}
        aria-describedby={error === "invalid" ? "post-error" : undefined}
        onChange={event => { setText(event.target.value); if (error === "invalid") setError(undefined); }}
        hint={<div className="field-footer">
          <span>Пост смогут прочитать все, у кого есть ссылка.</span>
          <span>{text.length} / {limit}</span>
        </div>} />
      {error && (
        <p id="post-error" className="error" role="alert">
          {error === "invalid" && "Проверьте текст поста. Одних пробелов или невидимых знаков недостаточно."}
          {error === "session" && <>Сессия завершена. <Link href="/login" target="_blank">Войдите снова</Link>.</>}
          {error === "denied" && "Вы больше не можете публиковать в этом сообществе. Проверьте участие или выберите другое место."}
          {error === "failed" && "Не удалось подтвердить публикацию. Повторная отправка может создать копию."}
          {error === "missingId" && "Пост опубликован, но получить ссылку на него не удалось."}
        </p>
      )}
      {error === "denied" || error === "session"
        ? <Button variant="secondary" onClick={refresh}>Обновить список сообществ</Button>
        : error !== "missingId" && (
          <Button type="submit" pending={pending}>{pending ? "Публикуем…" : "Опубликовать"}</Button>
        )}
    </form>
  );
}
