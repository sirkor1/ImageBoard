"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

type Membership = { role: "none" | "member" | "owner"; canPublish: boolean };
type State = Membership | "loading" | "guest" | "failed" | "unconfirmed" | "missing" | "joining" | "leaving";

function isMembership(value: unknown): value is Membership {
  return typeof value === "object" && value !== null && "role" in value && "canPublish" in value &&
    (value.role === "none" || value.role === "member" || value.role === "owner") &&
    typeof value.canPublish === "boolean";
}

export function MembershipPanel({ id }: { id: string }) {
  const url = `/api/communities/${id}/membership`;
  const [state, setState] = useState<State>("loading");

  useEffect(() => {
    if (state !== "loading") return;
    const request = new AbortController();
    async function read() {
      try {
        const response = await fetch(url, { cache: "no-store", signal: request.signal });
        if (response.status === 401) return setState("guest");
        if (response.status === 404) return setState("missing");
        const body: unknown = response.status === 200 ? await response.json() : null;
        if (!request.signal.aborted) setState(isMembership(body) ? body : "failed");
      } catch {
        if (!request.signal.aborted) setState("failed");
      }
    }

    void read();
    return () => request.abort();
  }, [state, url]);

  async function change(method: "PUT" | "DELETE") {
    setState(method === "PUT" ? "joining" : "leaving");
    try {
      const response = await fetch(url, { method, cache: "no-store" });
      if (response.status === 401) return setState("guest");
      if (response.status === 404) return setState("missing");
      // При конфликте роль могла измениться в другой сессии.
      setState(response.status === 204 || response.status === 409 ? "loading" : "unconfirmed");
    } catch {
      setState("unconfirmed");
    }
  }

  return (
    <section className="membership" aria-label="Участие в сообществе" aria-live="polite">
      {state === "loading" && <p className="hint">Проверяем участие…</p>}
      {state === "guest" && <p><Link href="/login">Войдите</Link>, чтобы вступить в сообщество.</p>}
      {state === "missing" && <p role="alert" className="error">Сообщество больше недоступно.</p>}
      {(state === "failed" || state === "unconfirmed") && (
        <>
          <p role="alert" className="error">
            {state === "failed" ? "Не удалось проверить участие." : "Не удалось подтвердить изменение."}
          </p>
          <button type="button" onClick={() => setState("loading")}>Проверить участие</button>
        </>
      )}
      {(state === "joining" || state === "leaving") && (
        <button type="button" disabled>{state === "joining" ? "Вступаем…" : "Выходим…"}</button>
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
            <button type="button" onClick={() => change("PUT")}>Вступить в сообщество</button>
          )}
          {state.role === "member" && (
            <button type="button" className="leave" onClick={() => change("DELETE")}>Выйти из сообщества</button>
          )}
        </>
      )}
    </section>
  );
}
