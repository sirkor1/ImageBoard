"use client";

import { Button, Field, Message } from "../../../components/ui/controls";
import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { createdId } from "../../api-values";
import { useCreatedRedirect } from "../../use-created-redirect";
import { useSession } from "../../use-session";
import { useHeaderAccount } from "../../header-account";
import { useRefreshOnReturn } from "../../posts/use-post-read";
import { validFields } from "../community";

export function CommunityForm() {
  const { session, lastUserId, refresh, signal } = useSession();
  useHeaderAccount(!!session && typeof session === "object");
  useRefreshOnReturn(refresh);
  if (session === null) return <p>Чтобы создать сообщество, <Link href="/login">войдите в аккаунт</Link>.</p>;

  return (
    <>
      {session === "loading" && <Message>Проверяем сессию…</Message>}
      {session === "failed" && (
        <>
          <Message kind="error">Не удалось проверить сессию.</Message>
          <Button onClick={refresh}>Проверить сессию</Button>
        </>
      )}
      {lastUserId && <CommunityEditor key={lastUserId} owner={lastUserId}
        signal={typeof session === "string" ? undefined : signal} refresh={refresh} />}
    </>
  );
}

function CommunityEditor({ owner, signal, refresh }: {
  owner: string; signal?: AbortSignal; refresh: () => void;
}) {
  const openCreated = useCreatedRedirect(!!signal);
  const [name, setName] = useState("");
  const [rules, setRules] = useState("");
  const submission = useRef<AbortController | null>(null);
  useEffect(() => () => submission.current?.abort(), []);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<"invalid" | "session" | "taken" | "failed" | "missingId">();
  const createdWithoutLink = error === "missingId";

  if (!signal) return null;

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!signal || signal.aborted || pending || createdWithoutLink) return;
    if (!validFields(name, rules)) {
      setError("invalid");
      return;
    }

    const request = new AbortController();
    submission.current = request;
    setPending(true);
    setError(undefined);
    try {
      const response = await fetch("/api/communities", {
        method: "POST",
        signal: request.signal,
        headers: { "Content-Type": "application/json", "X-Expected-User-Id": owner },
        body: JSON.stringify({ name, rules }),
      });
      switch (response.status) {
        case 201: {
          const id = await createdId(response, "communities");
          if (request.signal.aborted) return;
          if (id) {
            openCreated(`/communities/${id}`);
            return;
          }
          setError("missingId");
          break;
        }
        case 400: setError("invalid"); break;
        case 401:
          if (request.signal.aborted) return;
          setError("session");
          refresh();
          break;
        case 409: {
          const reason = (await response.json().catch(() => null))?.code;
          if (request.signal.aborted) return;
          if (reason === "name_taken") setError("taken");
          else {
            // Даже оборванное тело 409 может означать смену аккаунта.
            if (reason !== "account_changed") setError("failed");
            refresh();
          }
          break;
        }
        default: setError("failed");
      }
    } catch {
      if (request.signal.aborted) return;
      setError("failed");
    }
    setPending(false);
  }

  return (
    <form method="post" onSubmit={create} onInput={() => setError(undefined)} aria-busy={pending}>
      <p className="hint">Для создания сообщества нужен вход в аккаунт.</p>
      <Field label="Название" id="name" name="name" value={name} onChange={event => setName(event.target.value)} maxLength={100} required disabled={pending}
        readOnly={createdWithoutLink} aria-invalid={error === "taken"}
        aria-describedby={error === "taken" || error === "invalid" ? "community-error" : undefined}
        hint="До 100 символов. Название должно быть уникальным." />
      <Field as="textarea" label="Правила сообщества" id="rules" name="rules" value={rules} onChange={event => setRules(event.target.value)} rows={6} maxLength={4000}
        required disabled={pending} readOnly={createdWithoutLink}
        aria-describedby={error === "invalid" ? "community-error" : undefined}
        hint="До 4000 символов. Правила видны всем посетителям." />
      {error && (
        <p id="community-error" className="error" role="alert">
          {error === "invalid" && "Проверьте название и правила. Оба поля обязательны. Укажите название в одну строку."}
          {error === "session" && <>При отправке сессия была недействительна. Проверьте данные и отправьте форму снова.</>}
          {error === "taken" && "Это название уже занято. Выберите другое."}
          {error === "failed" && "Не удалось создать сообщество. Попробуйте ещё раз."}
          {createdWithoutLink && "Сообщество создано, но получить ссылку на него не удалось."}
        </p>
      )}
      {!createdWithoutLink && <Button type="submit" pending={pending}>{pending ? "Создаём…" : "Создать сообщество"}</Button>}
    </form>
  );
}
