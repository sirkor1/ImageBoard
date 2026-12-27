"use client";

import { ActionLink, Button, Field, Message } from "../../../components/ui/controls";
import Link from "next/link";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { hasContent, isUuid } from "../../api-values";
import { authorLabel } from "../../author-link";
import { AuthorPosts } from "../../posts/author-posts";
import { useRefreshOnReturn } from "../../posts/use-post-read";
import { useSession } from "../../use-session";

type PublicProfile = { userId: string; username: string; displayName: string; bio: string | null };
type ProfileState = { status: "loading" | "missing" | "failed" } | { status: "ready"; profile: PublicProfile };

async function readPublicProfile(response: Response, userId: string): Promise<PublicProfile> {
  const value = await response.json();
  if (!isUuid(value?.userId) || value.userId.toLowerCase() !== userId.toLowerCase() ||
      !hasContent(value.username) || typeof value.displayName !== "string" ||
      !(value.bio === null || typeof value.bio === "string")) {
    throw new Error("Некорректный ответ профиля");
  }
  return { userId: userId.toLowerCase(), username: value.username, displayName: value.displayName, bio: value.bio };
}

export function ProfilePanel({ userId }: { userId: string }) {
  const [state, setState] = useState<ProfileState>({ status: "loading" });
  const { session, lastUserId, signal, refresh } = useSession();
  useRefreshOnReturn(refresh);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const profileUrl = `/api/users/${encodeURIComponent(userId)}/profile`;

  useEffect(() => {
    const request = new AbortController();
    const { signal } = request;

    async function readProfile() {
      try {
        const response = await fetch(profileUrl, { cache: "no-store", signal, credentials: "omit" });
        if (signal.aborted) return;
        if (response.status === 404) {
          setState({ status: "missing" });
        } else if (response.status === 200) {
          const profile = await readPublicProfile(response, userId);
          if (!signal.aborted) setState({ status: "ready", profile });
        } else {
          setState({ status: "failed" });
        }
      } catch {
        if (!signal.aborted) setState({ status: "failed" });
      }
    }

    void readProfile();
    return () => request.abort();
  }, [profileUrl, loadAttempt, userId]);

  const onSaved = useCallback((profile: PublicProfile) => {
    setState({ status: "ready", profile });
  }, []);

  const posts = isUuid(userId) && (state.status === "loading" || state.status === "ready")
    ? <AuthorPosts key={userId} authorId={userId.toLowerCase()} viewerId={typeof session === "string" ? undefined : session?.userId ?? null}
        confirmed={state.status === "ready"} />
    : null;
  if (state.status !== "ready") {
    return (
      <section className="card" aria-labelledby="profile-title">
        <h1 id="profile-title">Профиль пользователя</h1>
        {state.status === "loading" && <Message>Загружаем профиль…</Message>}
        {state.status === "missing" && <Message kind="empty">Пользователь не найден.</Message>}
        {state.status === "failed" && (
          <>
            <Message kind="error">Не удалось загрузить профиль.</Message>
            <Button variant="secondary" onClick={() => {
              setState({ status: "loading" });
              setLoadAttempt((attempt) => attempt + 1);
            }}>Попробовать ещё раз</Button>
          </>
        )}
        {posts}
      </section>
    );
  }

  const { profile } = state;
  const ownsDraft = lastUserId === profile.userId;
  const canEdit = ownsDraft && typeof session !== "string" && session?.userId === lastUserId;
  return (
    <section className="card profile" aria-labelledby="profile-title">
      <h1 dir="auto" id="profile-title">{authorLabel(profile.displayName)}</h1>
      <p className="hint">@{profile.username}</p>
      {profile.bio && <p className="reading-text" dir="auto">{profile.bio}</p>}
      {canEdit && <p><ActionLink href="/posts/new">Написать пост</ActionLink></p>}
      {session === "failed" && (
        <>
          <Message kind="error">Не удалось проверить сессию.</Message>
          <Button variant="secondary" onClick={refresh}>Проверить сессию ещё раз</Button>
        </>
      )}
      {posts}
      {ownsDraft && (
        <ProfileEditor profile={profile} profileUrl={profileUrl} sessionSignal={canEdit ? signal : undefined}
          refresh={refresh} onSaved={onSaved} />
      )}
    </section>
  );
}

function ProfileEditor({ profile, profileUrl, sessionSignal, refresh, onSaved }: {
  profile: PublicProfile;
  profileUrl: string;
  sessionSignal?: AbortSignal;
  refresh: () => void;
  onSaved: (profile: PublicProfile) => void;
}) {
  const [displayName, setDisplayName] = useState(profile.displayName);
  const [bio, setBio] = useState(profile.bio ?? "");
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState<"saved" | "session" | "forbidden" | "invalid" | "failed">();

  // Запись принадлежит редактору, а проверка сессии может смениться во время PUT.
  // Обновляем публичные поля только после подтверждения того же владельца.
  const [savedProfile, setSavedProfile] = useState<PublicProfile>();
  useEffect(() => {
    if (savedProfile && savedProfile !== profile && sessionSignal && !sessionSignal.aborted) onSaved(savedProfile);
  }, [savedProfile, profile, sessionSignal, onSaved]);

  // Пока проверяем прежнего владельца, поля остаются в памяти компонента, но отсутствуют в DOM.
  if (!sessionSignal) return null;

  async function saveProfile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!sessionSignal || sessionSignal.aborted || pending) return;
    setNotice(undefined);
    setPending(true);
    try {
      const response = await fetch(profileUrl, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ displayName, bio }),
      });

      switch (response.status) {
        case 200: {
          const saved = await readPublicProfile(response, profile.userId);
          setDisplayName(saved.displayName);
          setBio(saved.bio ?? "");
          setSavedProfile(saved);
          setNotice("saved");
          break;
        }
        case 400:
          setNotice("invalid");
          break;
        case 401:
        case 403:
          setNotice(response.status === 401 ? "session" : "forbidden");
          if (!sessionSignal.aborted) refresh();
          break;
        default:
          setNotice("failed");
      }
    } catch {
      setNotice("failed");
    } finally {
      setPending(false);
    }
  }

  return (
    <form className="profile-editor" method="post" onSubmit={saveProfile} aria-label="Редактирование профиля" aria-busy={pending}>
      <h2>Редактирование профиля</h2>
      <Field label="Отображаемое имя" id="displayName" name="displayName" maxLength={64}
        hint="До 64 символов. Если оставить поле пустым, будет видно имя пользователя." value={displayName} disabled={pending} onChange={(event) => {
          setNotice(undefined);
          setDisplayName(event.target.value);
        }} />
      <Field as="textarea" label="О себе" id="bio" name="bio" rows={4} maxLength={500}
        hint="До 500 символов. Описание видят все." value={bio} disabled={pending} onChange={(event) => {
          setNotice(undefined);
          setBio(event.target.value);
        }} />
      {notice === "saved" && <Message>Профиль сохранён.</Message>}
      {notice === "session" && <Message kind="error">Сессия истекла. <Link href="/login">Войти</Link></Message>}
      {notice === "forbidden" && <Message kind="error">Редактировать профиль может только владелец.</Message>}
      {notice === "invalid" && <Message kind="error">Проверьте отображаемое имя и описание.</Message>}
      {notice === "failed" && <Message kind="error">Не удалось сохранить профиль. Попробуйте ещё раз.</Message>}
      <Button type="submit" pending={pending}>{pending ? "Сохраняем…" : "Сохранить профиль"}</Button>
    </form>
  );
}
