"use client";

import { Button, Field, Message } from "../../../components/ui/controls";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { tagKey } from "../../tags/tag-key";
import { accountChanges } from "../../account-changes";
import { createdId, hasContent, isUuid } from "../../api-values";
import { isCommunitySummary, type CommunitySummary } from "../../communities/community";
import { useCreatedRedirect } from "../../use-created-redirect";
import { readSession } from "../../use-session";
import { useHeaderAccount } from "../../header-account";
import { AccountLinks } from "../../guest-access";
import { useRefreshOnReturn } from "../use-post-read";

type Choices = CommunitySummary[] | "loading" | "pending" | "guest" | "failed" | "sessionFailed";
type ErrorCode = "invalid" | "session" | "denied" | "failed" | "missingId";
const limit = 10_000;

export function PostForm({ initialId }: { initialId: string }) {
  const [author, setAuthor] = useState<{ userId?: string; initialId: string }>({ initialId });
  const [choices, setChoices] = useState<Choices>("loading");
  useHeaderAccount(!!author.userId && choices !== "sessionFailed" && choices !== "loading");
  const [attempt, setAttempt] = useState(0);
  const active = useRef<AbortController | null>(null);

  useEffect(() => {
    const request = new AbortController();
    active.current = request;
    const options = { cache: "no-store", signal: request.signal } as const;
    function signedOut() {
      setAuthor({ initialId: "" });
      setChoices("guest");
    }

    async function readChoices() {
      const user = await readSession(request.signal);
      if (request.signal.aborted) return;
      if (user === null) return signedOut();
      if (user === "failed") return setChoices("sessionFailed");
      const { userId } = user;
      // Предвыбор из ссылки принадлежит только первому подтверждённому автору.
      setAuthor(previous => ({
        userId,
        initialId: previous.userId && previous.userId !== userId ? "" : previous.initialId,
      }));
      setChoices("pending");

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
    active.current?.abort();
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
  const confirmed = choices !== "loading" && choices !== "sessionFailed" && choices !== "guest";
  const openCreated = useCreatedRedirect(confirmed);
  const [destination, setDestination] = useState(isUuid(initialId) ? initialId.toLowerCase() : "");
  const [text, setText] = useState("");
  const [tags, setTags] = useState<string[]>([]);
  const [draft, setDraft] = useState("");
  const [tagError, setTagError] = useState<string>();
  const tagInput = useRef<HTMLInputElement>(null);

  function addTags(value: string, confirm = false) {
    const parts = value.split(",");
    const rest = confirm ? "" : parts.pop()!;
    const next = new Set(tags);
    for (const part of parts) {
      const key = tagKey(part);
      if (!key || (next.size === 5 && !next.has(key))) {
        setTagError(!key ? "Введите от 1 до 32 символов. Используйте буквы, цифры и разделители между ними." :
          "Можно добавить до пяти тегов.");
        setDraft(value);
        tagInput.current?.focus();
        return null;
      }
      next.add(key);
    }
    const result = Array.from(next);
    setTags(result);
    setDraft(rest);
    setTagError(undefined);
    return result;
  }
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ErrorCode>();
  const locked = pending || error === "missingId";
  const submission = useRef<AbortController | null>(null);

  useEffect(() => () => submission.current?.abort(), []);
  if (choices === "loading" && error === "denied") setError(undefined);

  const selected = Array.isArray(choices) ? choices.find(choice => choice.id === destination) : undefined;
  const withoutCommunity = destination === "none";
  async function publish(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!userId || !confirmed || locked || (!withoutCommunity && !selected) || error === "denied") return;
    if (!hasContent(text) || text.length > limit) return setError("invalid");
    const keys = draft ? addTags(draft, true) : tags;
    if (!keys) return;
    const request = new AbortController();
    submission.current = request;
    setPending(true);
    setError(undefined);
    try {
      const response = await fetch("/api/posts", {
        method: "POST",
        signal: request.signal,
        headers: { "Content-Type": "application/json", "X-Expected-User-Id": userId },
        body: JSON.stringify({ communityId: withoutCommunity ? null : destination, text, tags: keys.length ? keys : undefined }),
      });
      switch (response.status) {
        case 201: {
          const id = await createdId(response, "posts");
          if (request.signal.aborted) return;
          if (id) {
            openCreated(`/posts/${id}`);
            return;
          }
          setError("missingId");
          break;
        }
        case 401:
        case 409:
          // Для поста единственный конфликт — смена аккаунта. Тело могло оборваться.
          if (request.signal.aborted) return;
          if (response.status === 401) setError("session");
          refresh();
          break;
        case 400: {
          const problem = await response.json().catch(() => null);
          if (request.signal.aborted) return;
          if (Object.keys(problem?.errors ?? {}).some(field => /tags/i.test(field))) {
            setTagError("Проверьте теги. Не удалось опубликовать пост.");
          } else setError("invalid");
          break;
        }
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
  if (choices === "guest") return (
    <>
      <p>Чтобы опубликовать пост, нужен аккаунт.</p>
      <AccountLinks />
    </>
  );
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
        aria-describedby={error === "invalid" ? "post-text-error" : undefined}
        onChange={event => { setText(event.target.value); if (error === "invalid" || error === "session") setError(undefined); }}
        hint={<div className="field-footer">
          <span>Пост смогут прочитать все, у кого есть ссылка.</span>
          <span>{text.length} / {limit}</span>
        </div>} />
      {error === "invalid" && (
        <p id="post-text-error" className="error" role="alert">
          Проверьте текст поста. Одних пробелов или невидимых знаков недостаточно.
        </p>
      )}
      <div className="field">
        <Field label="Теги" id="tags" ref={tagInput} value={draft} readOnly={locked} autoComplete="off"
          hint="Необязательно. До пяти тегов по 32 символа. Нажмите Enter или поставьте запятую."
          error={tagError} onChange={event => addTags(event.target.value)}
          onKeyDown={event => {
            if (event.key === "Enter" && !event.nativeEvent.isComposing) {
              event.preventDefault();
              if (draft && !locked) addTags(draft, true);
            }
          }} />
        {tags.length > 0 && <div className="tags">
          {tags.map(key => <Button key={key} variant="secondary" disabled={locked}
            aria-label={`Убрать #${key}`} onClick={() => {
              setTags(tags.filter(tag => tag !== key));
              setTagError(undefined);
              tagInput.current?.focus();
            }}><bdi>#{key}</bdi> ×</Button>)}
        </div>}
      </div>
      {error && error !== "invalid" && (
        <p id="post-error" className="error" role="alert">
          {error === "session" && <>При отправке сессия была недействительна. Проверьте текст и отправьте пост снова.</>}
          {error === "denied" && "Вы больше не можете публиковать в этом сообществе. Проверьте участие или выберите другое место."}
          {error === "failed" && "Не удалось подтвердить публикацию. Повторная отправка может создать копию."}
          {error === "missingId" && "Пост опубликован, но получить ссылку на него не удалось."}
        </p>
      )}
      {error === "denied"
        ? <Button variant="secondary" onClick={refresh}>Обновить список сообществ</Button>
        : error !== "missingId" && (
          <Button type="submit" pending={pending}>{pending ? "Публикуем…" : "Опубликовать"}</Button>
        )}
    </form>
  );
}
