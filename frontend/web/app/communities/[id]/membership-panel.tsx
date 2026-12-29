"use client";

import { ActionLink, Button, Message } from "../../../components/ui/controls";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { accountChanges, invalidateSession } from "../../account-changes";

type Membership = { role: "none" | "member" | "owner"; canPublish: boolean };
type State = Membership | "loading" | "guest" | "failed" | "unconfirmed" | "missing" | "joining" | "leaving";

function isMembership(value: unknown): value is Membership {
  return typeof value === "object" && value !== null && "role" in value && "canPublish" in value &&
    (value.role === "none" || value.role === "member" || value.role === "owner") &&
    typeof value.canPublish === "boolean";
}

export function MembershipPanel({ id, confirmed }: { id: string; confirmed: boolean }) {
  const url = `/api/communities/${id}/membership`;
  const [state, setState] = useState<State>("loading");
  const [readVersion, setReadVersion] = useState(0);
  const [clickLocked, setClickLocked] = useState(false);
  const changing = state === "joining" || state === "leaving";
  const signedIn = useRef(false);

  const showGuest = useCallback(() => {
    setState("guest");
    // Обновляем ленту при потере сессии, но не повторяем её загрузку для каждого гостя.
    if (signedIn.current) invalidateSession();
    signedIn.current = false;
  }, []);

  const reload = useCallback(() => {
    setState("loading");
    // Предыдущий GET мог начаться до смены сессии в другой вкладке.
    setReadVersion(version => version + 1);
  }, []);

  useEffect(() => {
    if (changing) return;
    function onReturn() {
      if (document.visibilityState === "visible") reload();
    }
    function onAccountChange(event: MessageEvent) {
      if (event.data === "session" || event.data === id) onReturn();
    }

    window.addEventListener("focus", onReturn);
    document.addEventListener("visibilitychange", onReturn);
    accountChanges?.addEventListener("message", onAccountChange);
    return () => {
      window.removeEventListener("focus", onReturn);
      document.removeEventListener("visibilitychange", onReturn);
      accountChanges?.removeEventListener("message", onAccountChange);
    };
  }, [changing, id, reload]);

  useEffect(() => {
    if (!clickLocked) return;
    // При быстром ответе второй клик попадает на противоположное действие.
    const timer = window.setTimeout(() => setClickLocked(false), 500);
    return () => window.clearTimeout(timer);
  }, [clickLocked]);

  useEffect(() => {
    const request = new AbortController();
    async function read() {
      try {
        const response = await fetch(url, { cache: "no-store", signal: request.signal });
        if (request.signal.aborted) return;
        if (response.status === 401) return showGuest();
        if (response.status === 404) return setState("missing");
        const body: unknown = response.status === 200 ? await response.json() : null;
        if (request.signal.aborted) return;
        if (!isMembership(body)) return setState("failed");
        signedIn.current = true;
        setState(body);
      } catch {
        if (!request.signal.aborted) setState("failed");
      }
    }

    void read();
    return () => request.abort();
  }, [readVersion, url, showGuest]);

  async function change(method: "PUT" | "DELETE") {
    setClickLocked(true);
    setState(method === "PUT" ? "joining" : "leaving");
    try {
      const response = await fetch(url, { method, cache: "no-store" });
      if (response.status === 401) return showGuest();
      if (response.status === 404) return setState("missing");
      if (response.status === 204) accountChanges?.postMessage(id);
      // При конфликте роль могла измениться в другой сессии.
      if (response.status === 204 || response.status === 409) reload();
      else setState("unconfirmed");
    } catch {
      setState("unconfirmed");
    }
  }

  if (!confirmed) return null;

  return (
    <section className="membership" aria-label="Участие в сообществе" aria-live="polite">
      {state === "loading" && <p className="hint">Проверяем участие…</p>}
      {state === "guest" && (
        <>
          <p><Link href="/login">Войдите</Link>, чтобы вступить в сообщество.</p>
          <ActionLink href={`/posts/new?communityId=${id}`}>Написать пост</ActionLink>
        </>
      )}
      {state === "missing" && <Message kind="error">Сообщество больше недоступно.</Message>}
      {(state === "failed" || state === "unconfirmed") && (
        <>
          <Message kind="error">
            {state === "failed" ? "Не удалось проверить участие." : "Не удалось подтвердить изменение."}
          </Message>
          <Button variant="secondary" onClick={reload}>Проверить участие</Button>
        </>
      )}
      {changing && (
        <Button pending>{state === "joining" ? "Вступаем…" : "Выходим…"}</Button>
      )}
      {typeof state === "object" && (
        <>
          <div>
            <strong>{state.role === "owner" ? "Вы владелец сообщества" :
              state.role === "member" ? "Вы участник сообщества" : "Вы не состоите в сообществе"}</strong>
            <p className="hint">{state.canPublish ? "Можно публиковать посты." : "Публикация недоступна."}
              {state.role === "owner" && " Владелец не может выйти из сообщества."}</p>
          </div>
          {state.role === "none" && (
            <Button disabled={clickLocked} onClick={() => change("PUT")}>Вступить в сообщество</Button>
          )}
          {state.role === "member" && (
            <Button variant="secondary" disabled={clickLocked} onClick={() => change("DELETE")}>Выйти из сообщества</Button>
          )}
          {state.canPublish && (
            <p className="write-post"><ActionLink href={`/posts/new?communityId=${id}`}>Написать пост</ActionLink></p>
          )}
        </>
      )}
    </section>
  );
}
