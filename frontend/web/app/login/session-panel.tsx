"use client";

import { ActionLink, Button, Field, Message } from "../../components/ui/controls";
import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { accountChanges } from "../account-changes";
import { hasContent } from "../api-values";
import { AuthorLink } from "../author-link";
import { useRefreshOnReturn } from "../posts/use-post-read";
import { parseSession, readSession, sessionUrl, useSession } from "../use-session";

type Author = { userId: string; displayName: string };

export function SessionPanel() {
  const { session, lastUserId, signal, refresh, update } = useSession();
  useRefreshOnReturn(refresh);
  const [author, setAuthor] = useState<Author>();
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<{ message: string; signal: AbortSignal }>();
  const error = failure?.signal === signal ? failure?.message : undefined;

  const userId = typeof session === "string" ? undefined : session?.userId;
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
        const profile = response.ok ? await response.json() : null;
        if (!request.signal.aborted && profile?.userId === userId && hasContent(profile.displayName)) {
          setAuthor({ userId: profile.userId, displayName: profile.displayName });
        }
      } catch {
        // Если профиль временно недоступен, ссылка использует имя пользователя.
      }
    }

    void readAuthor();
    return () => request.abort();
  }, [userId]);

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (session !== null || !signal || signal.aborted || pending) return;
    const fields = new FormData(event.currentTarget);
    setPending(true);
    setFailure(undefined);

    try {
      const response = await fetch(sessionUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: fields.get("username"), password: fields.get("password") }),
      });
      if (response.ok) {
        // Cookie уже могла измениться, даже если чтение тела ответа прервётся.
        accountChanges?.postMessage("session");
        const signedIn = parseSession(await response.json().catch(() => null));
        if (signedIn && !signal.aborted) update(signedIn, signal);
        else void refresh();
      } else if (response.status === 401) {
        setFailure({ signal, message: "Неверное имя пользователя или пароль." });
      } else if (response.status === 429) {
        setFailure({ signal, message: "Слишком много попыток входа. Попробуйте чуть позже." });
      } else {
        setFailure({ signal, message: "Вход временно недоступен. Попробуйте ещё раз." });
      }
    } catch {
      setFailure({ signal, message: "Вход временно недоступен. Попробуйте ещё раз." });
    } finally {
      setPending(false);
    }
  }

  async function signOut() {
    if (!userId || !signal || signal.aborted || pending) return;
    setPending(true);
    setFailure(undefined);

    try {
      // Cookie общая для вкладок. Уведомление о смене пользователя могло не дойти.
      const current = await readSession(signal);
      if (signal.aborted) return;
      if (!current || current === "failed" || current.userId !== userId) return update(current, signal);
      const response = await fetch(sessionUrl, { method: "DELETE" });
      if (response.status === 204 || response.status === 401) {
        accountChanges?.postMessage("session");
        if (signal.aborted) void refresh();
        else update(null, signal);
      } else {
        setFailure({ signal, message: "Не удалось выйти. Попробуйте ещё раз." });
      }
    } catch {
      setFailure({ signal, message: "Не удалось выйти. Попробуйте ещё раз." });
    } finally {
      setPending(false);
    }
  }

  if (session && typeof session !== "string") {
    return (
      <section className="card" aria-labelledby="session-title">
        <h1 id="session-title">Вы вошли</h1>
        <p><strong><AuthorLink userId={session.userId}
          displayName={author?.userId === session.userId ? author.displayName : session.username} /></strong></p>
        <p><ActionLink href="/posts/new">Написать пост</ActionLink></p>
        <p><ActionLink variant="secondary" href="/communities/new">Создать сообщество</ActionLink></p>
        <p><Link href="/history">Просмотренное</Link></p>
        <p><Link href="/settings/ignored-tags">Игнорируемые теги</Link></p>
        {signal && <ModerationLink key={session.userId} userId={session.userId} signal={signal} update={update} />}
        {error && <Message kind="error">{error}</Message>}
        <Button variant="text" onClick={signOut} pending={pending}>{pending ? "Выходим…" : "Выйти"}</Button>
      </section>
    );
  }

  return (
    <section className="card" aria-labelledby="login-title">
      <h1 id="login-title">Вход</h1>
      {session === "loading" && <Message>Проверяем сессию…</Message>}
      {session === "failed" && (
        <>
          <Message kind="error">Не удалось проверить сессию.</Message>
          <Button onClick={refresh}>Попробовать ещё раз</Button>
        </>
      )}
      {lastUserId === null && (
        <div hidden={session !== null}>
          <form method="post" onSubmit={signIn} aria-busy={pending}>
            <Field id="username" label="Имя пользователя" name="username" autoComplete="username"
              autoCapitalize="none" spellCheck={false} required />
            <Field id="password" label="Пароль" name="password" type="password" autoComplete="current-password" required />
            {error && <Message kind="error">{error}</Message>}
            <Button type="submit" pending={pending}>{pending ? "Входим…" : "Войти"}</Button>
          </form>
          <p>Нет учётной записи? <Link href="/register">Зарегистрироваться</Link></p>
        </div>
      )}
    </section>
  );
}

function ModerationLink({ userId, signal, update }: {
  userId: string;
  signal: AbortSignal;
  update: ReturnType<typeof useSession>["update"];
}) {
  const [allowed, setAllowed] = useState(false);
  useEffect(() => {
    const request = new AbortController();
    async function check() {
      try {
        const response = await fetch("/api/moderation/access", {
          cache: "no-store", signal: request.signal, headers: { "X-Expected-User-Id": userId },
        });
        if (response.status === 401 || response.status === 409) {
          const current = await readSession(request.signal);
          if (!request.signal.aborted && !signal.aborted) update(current, signal);
          return;
        }
        const access = response.status === 200 ? await response.json() : null;
        if (!request.signal.aborted && access?.canModerate === true) setAllowed(true);
      } catch {
        // Пока назначение не подтверждено, оставляем только обычные действия аккаунта.
      }
    }
    void check();
    return () => request.abort();
  }, [userId, signal, update]);

  return allowed ? <p><ActionLink variant="secondary" href="/moderation">Очередь жалоб</ActionLink></p> : null;
}
