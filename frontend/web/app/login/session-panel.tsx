"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { accountChanges } from "../account-changes";
import { isUuid } from "../api-values";
import { AuthorLink } from "../author-link";

type Session = { userId: string; username: string };
type Author = { userId: string; displayName: string };

const sessionUrl = "/api/identity/session";

export function SessionPanel() {
  const [session, setSession] = useState<Session | null>();
  const [author, setAuthor] = useState<Author>();
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [loadFailed, setLoadFailed] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string>();

  useEffect(() => {
    const request = new AbortController();

    async function readSession() {
      try {
        const response = await fetch(sessionUrl, { cache: "no-store", signal: request.signal });
        if (response.status === 401) {
          setSession(null);
        } else if (response.ok) {
          setSession(await response.json() as Session);
        } else {
          setLoadFailed(true);
        }
      } catch {
        if (!request.signal.aborted) setLoadFailed(true);
      }
    }

    void readSession();
    return () => request.abort();
  }, [loadAttempt]);

  const userId = session?.userId;
  useEffect(() => {
    if (!userId) return;
    const request = new AbortController();
    const url = `/api/users/${encodeURIComponent(userId)}/profile`;

    async function readAuthor() {
      try {
        const response = await fetch(url, {
          cache: "no-store",
          credentials: "omit",
          signal: request.signal,
        });
        if (response.ok) setAuthor(await response.json() as Author);
      } catch {
        // Если профиль временно недоступен, ссылка использует имя пользователя.
      }
    }

    void readAuthor();
    return () => request.abort();
  }, [userId]);

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    setPending(true);
    setError(undefined);

    try {
      const response = await fetch(sessionUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: fields.get("username"), password: fields.get("password") }),
      });
      if (response.ok) {
        // Cookie уже могла измениться, даже если чтение тела ответа прервётся.
        accountChanges?.postMessage("session");
        const signedIn = await response.json().catch(() => null);
        if (isUuid(signedIn?.userId) && typeof signedIn.username === "string" && signedIn.username) {
          setSession(signedIn);
        } else {
          setSession(undefined);
          setLoadAttempt(value => value + 1);
        }
      } else if (response.status === 401) {
        setError("Неверное имя пользователя или пароль.");
      } else if (response.status === 429) {
        setError("Слишком много попыток входа. Попробуйте чуть позже.");
      } else {
        setError("Вход временно недоступен. Попробуйте ещё раз.");
      }
    } catch {
      setError("Вход временно недоступен. Попробуйте ещё раз.");
    } finally {
      setPending(false);
    }
  }

  async function signOut() {
    setPending(true);
    setError(undefined);

    try {
      const response = await fetch(sessionUrl, { method: "DELETE" });
      if (response.status === 204 || response.status === 401) {
        setSession(null);
        accountChanges?.postMessage("session");
      } else {
        setError("Не удалось выйти. Попробуйте ещё раз.");
      }
    } catch {
      setError("Не удалось выйти. Попробуйте ещё раз.");
    } finally {
      setPending(false);
    }
  }

  if (session === undefined) {
    return (
      <section className="card" aria-labelledby="login-title">
        <h1 id="login-title">Вход</h1>
        {loadFailed ? (
          <>
            <p role="alert" className="error">Не удалось проверить сессию.</p>
            <button type="button" onClick={() => {
              setLoadFailed(false);
              setLoadAttempt((attempt) => attempt + 1);
            }}>Попробовать ещё раз</button>
          </>
        ) : <p role="status">Проверяем сессию…</p>}
      </section>
    );
  }

  if (session) {
    return (
      <section className="card" aria-labelledby="session-title">
        <h1 id="session-title">Вы вошли</h1>
        <p><strong><AuthorLink userId={session.userId}
          displayName={author?.userId === session.userId ? author.displayName : session.username} /></strong></p>
        <p><Link href="/posts/new">Написать пост</Link></p>
        <p><Link href="/communities/new">Создать сообщество</Link></p>
        {error && <p role="alert" className="error">{error}</p>}
        <button type="button" onClick={signOut} disabled={pending}>{pending ? "Выходим…" : "Выйти"}</button>
      </section>
    );
  }

  return (
    <section className="card" aria-labelledby="login-title">
      <h1 id="login-title">Вход</h1>
      <form method="post" onSubmit={signIn} aria-busy={pending}>
        <div className="field">
          <label htmlFor="username">Имя пользователя</label>
          <input id="username" name="username" autoComplete="username" autoCapitalize="none" spellCheck={false} required />
        </div>
        <div className="field">
          <label htmlFor="password">Пароль</label>
          <input id="password" name="password" type="password" autoComplete="current-password" required />
        </div>
        {error && <p role="alert" className="error">{error}</p>}
        <button type="submit" disabled={pending}>{pending ? "Входим…" : "Войти"}</button>
      </form>
      <p>Нет учётной записи? <Link href="/register">Зарегистрироваться</Link></p>
    </section>
  );
}
