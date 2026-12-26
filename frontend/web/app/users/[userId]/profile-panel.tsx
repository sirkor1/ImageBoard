"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { authorLabel } from "../../author-link";
import { AuthorPosts } from "../../posts/author-posts";

type PublicProfile = { userId: string; username: string; displayName: string; bio: string | null };
type ProfileState = { status: "loading" | "missing" | "failed" } | { status: "ready"; profile: PublicProfile };

export function ProfilePanel({ userId }: { userId: string }) {
  const [state, setState] = useState<ProfileState>({ status: "loading" });
  const [viewerId, setViewerId] = useState<string>();
  const [loadAttempt, setLoadAttempt] = useState(0);
  const profileUrl = `/api/users/${encodeURIComponent(userId)}/profile`;

  useEffect(() => {
    const request = new AbortController();
    const options = { cache: "no-store", signal: request.signal } as const;

    async function readProfile() {
      try {
        const response = await fetch(profileUrl, { ...options, credentials: "omit" });
        if (response.status === 404) {
          setState({ status: "missing" });
        } else if (response.ok) {
          setState({ status: "ready", profile: await response.json() as PublicProfile });
        } else {
          setState({ status: "failed" });
        }
      } catch {
        if (!request.signal.aborted) setState({ status: "failed" });
      }
    }

    async function readSession() {
      try {
        const response = await fetch("/api/identity/session", options);
        if (response.ok) {
          const session = await response.json() as { userId: string };
          setViewerId(session.userId);
        }
      } catch {
        // Публичный профиль доступен независимо от запроса сессии.
      }
    }

    void readProfile();
    void readSession();
    return () => request.abort();
  }, [profileUrl, loadAttempt]);

  if (state.status !== "ready") {
    return (
      <section className="card" aria-labelledby="profile-title">
        <h1 id="profile-title">Профиль пользователя</h1>
        {state.status === "loading" && <p role="status">Загружаем профиль…</p>}
        {state.status === "missing" && <p>Пользователь не найден.</p>}
        {state.status === "failed" && (
          <>
            <p role="alert" className="error">Не удалось загрузить профиль.</p>
            <button type="button" onClick={() => {
              setState({ status: "loading" });
              setLoadAttempt((attempt) => attempt + 1);
            }}>Попробовать ещё раз</button>
          </>
        )}
      </section>
    );
  }

  const { profile } = state;
  return (
    <section className="card profile" aria-labelledby="profile-title">
      <h1 id="profile-title">{authorLabel(profile.displayName)}</h1>
      <p className="hint">@{profile.username}</p>
      {profile.bio && <p className="profile-bio">{profile.bio}</p>}
      {viewerId === profile.userId && <p><Link href="/posts/new">Написать пост</Link></p>}
      <AuthorPosts key={profile.userId} authorId={profile.userId} />
      {viewerId === profile.userId && (
        <ProfileEditor profile={profile} profileUrl={profileUrl} onSaved={(saved) => {
          setState({ status: "ready", profile: saved });
        }} />
      )}
    </section>
  );
}

function ProfileEditor({ profile, profileUrl, onSaved }: {
  profile: PublicProfile;
  profileUrl: string;
  onSaved: (profile: PublicProfile) => void;
}) {
  const [displayName, setDisplayName] = useState(profile.displayName);
  const [bio, setBio] = useState(profile.bio ?? "");
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState<"saved" | "session" | "forbidden" | "invalid" | "failed">();

  async function saveProfile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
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
          const saved = await response.json() as PublicProfile;
          setDisplayName(saved.displayName);
          setBio(saved.bio ?? "");
          onSaved(saved);
          setNotice("saved");
          break;
        }
        case 400:
          setNotice("invalid");
          break;
        case 401:
          setNotice("session");
          break;
        case 403:
          setNotice("forbidden");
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
      <div className="field">
        <label htmlFor="displayName">Отображаемое имя</label>
        <input id="displayName" name="displayName" maxLength={64} value={displayName}
          disabled={pending} onChange={(event) => {
            setNotice(undefined);
            setDisplayName(event.target.value);
          }} />
      </div>
      <div className="field">
        <label htmlFor="bio">О себе</label>
        <textarea id="bio" name="bio" rows={4} maxLength={500} value={bio}
          disabled={pending} onChange={(event) => {
            setNotice(undefined);
            setBio(event.target.value);
          }} />
      </div>
      {notice === "saved" && <p className="hint" role="status">Профиль сохранён.</p>}
      {notice === "session" && <p className="error" role="alert">Сессия истекла. <Link href="/login">Войти</Link></p>}
      {notice === "forbidden" && <p className="error" role="alert">Редактировать профиль может только владелец.</p>}
      {notice === "invalid" && <p className="error" role="alert">Проверьте отображаемое имя и описание.</p>}
      {notice === "failed" && <p className="error" role="alert">Не удалось сохранить профиль. Попробуйте ещё раз.</p>}
      <button type="submit" disabled={pending}>{pending ? "Сохраняем…" : "Сохранить профиль"}</button>
    </form>
  );
}
