"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { Button, Message } from "../../components/ui/controls";
import { accountChanges, invalidateSession } from "../account-changes";
import { useRefreshOnReturn } from "../posts/use-post-read";
import { useSession } from "../use-session";
import { useHeaderAccount } from "../header-account";
import { isTagKey } from "./tag-key";

const url = "/api/me/ignored-tags";
const changed = "ignored-tags";

type Preferences = {
  viewerId?: string;
  status: "loading" | "guest" | "failed" | "ready";
  keys: Set<string>;
  pending: boolean;
  error: boolean;
  retry: () => void;
  save: (key: string, ignore: boolean) => Promise<boolean>;
};

const Context = createContext<Preferences | null>(null);
export const usePreferences = () => useContext(Context);

type Props = { children: ReactNode; onSaved?: () => void };

export function TagPreferences({ viewerId, ...props }: Props & { viewerId?: string | null }) {
  return viewerId !== undefined ? <KnownViewer {...props} userId={viewerId} /> : <SessionViewer {...props} />;
}

function KnownViewer({ userId, ...props }: Props & { userId: string | null }) {
  const [attempt, setAttempt] = useState(0);
  const refresh = useCallback(() => setAttempt(value => value + 1), []);
  return <PreferencesProvider {...props} userId={userId} attempt={attempt} refresh={refresh} />;
}

function SessionViewer(props: Props) {
  const { session, signal, refresh } = useSession();
  useHeaderAccount(!!session && typeof session === "object");
  const userId = session && typeof session === "object" ? session.userId : session;
  return <PreferencesProvider {...props} userId={userId} signal={signal} refresh={refresh} />;
}

function PreferencesProvider({ children, onSaved, userId, signal, attempt, refresh }: Props & {
  userId: string | null; signal?: AbortSignal; attempt?: number; refresh: () => void;
}) {
  const [snapshot, setSnapshot] = useState<{ session?: AbortSignal; signal: AbortSignal; keys: Set<string> | null }>();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(false);
  const writing = useRef(false);
  const refreshAfterSave = useRef(false);
  const current = snapshot?.session === signal ? snapshot : undefined;
  const viewerId = userId && userId !== "loading" && userId !== "failed" ? userId : undefined;
  const keys = current?.keys;
  const status = userId === null ? "guest" : userId === "failed" || keys === null ? "failed"
    : keys ? "ready" : "loading";

  const reload = useCallback(() => {
    if (writing.current) refreshAfterSave.current = true;
    else refresh();
  }, [refresh]);
  useRefreshOnReturn(reload);
  useEffect(() => {
    function receive(event: MessageEvent) {
      if (event.data === changed) reload();
    }
    accountChanges?.addEventListener("message", receive);
    return () => accountChanges?.removeEventListener("message", receive);
  }, [reload]);

  useEffect(() => {
    if (!viewerId) return;
    const request = new AbortController();
    async function read(id: string, token: AbortSignal) {
      let result: Set<string> | null = null;
      try {
        const response = await fetch(url, {
          cache: "no-store", headers: { "X-Expected-User-Id": id }, signal: token,
        });
        if (response.status === 200) {
          const body: unknown = await response.json();
          if (Array.isArray(body) && body.every(isTagKey))
            result = new Set(body);
        }
      } catch {
        // Отказ при чтении личной настройки не блокирует публичные карточки.
      }
      if (!token.aborted && !signal?.aborted) {
        setSnapshot({ session: signal, signal: token, keys: result });
        setError(false);
      }
    }
    void read(viewerId, request.signal);
    return () => request.abort();
  }, [viewerId, signal, attempt]);

  async function save(key: string, ignore: boolean) {
    const token = current?.signal;
    if (!keys || !userId || !token || token.aborted || signal?.aborted || writing.current) return false;
    writing.current = true;
    setPending(true);
    setError(false);
    try {
      const response = await fetch(`${url}/${encodeURIComponent(key)}`, {
        method: ignore ? "PUT" : "DELETE", cache: "no-store", signal: token,
        headers: { "X-Expected-User-Id": userId },
      });
      if (token.aborted || signal?.aborted) return false;
      if (response.status === 401 || response.status === 409) invalidateSession();
      if (response.status !== 204) throw new Error();
      const next = new Set(keys);
      if (ignore) next.add(key);
      else next.delete(key);
      setSnapshot({ session: signal, signal: token, keys: next });
      accountChanges?.postMessage(changed);
      onSaved?.();
      return true;
    } catch {
      if (!token.aborted && !signal?.aborted) setError(true);
      return false;
    } finally {
      writing.current = false;
      setPending(false);
      if (refreshAfterSave.current) {
        refreshAfterSave.current = false;
        if (!token.aborted && !signal?.aborted) refresh();
      }
    }
  }

  return (
    <Context.Provider value={{ viewerId, status, keys: keys ?? new Set(), pending, error, save, retry: refresh }}>
      {children}
      {status === "ready" && error && <Message kind="error">Изменение не сохранено. Попробуйте ещё раз.</Message>}
    </Context.Provider>
  );
}

export function IgnoreButton({ tag, compact = false }: { tag: string; compact?: boolean }) {
  const preferences = usePreferences();
  if (!compact && preferences?.status === "failed") {
    return <Button variant="secondary" onClick={preferences.retry}>Загрузить настройки ещё раз</Button>;
  }
  if (preferences?.status !== "ready") return null;
  const ignored = preferences.keys.has(tag);
  const label = ignored ? "Перестать игнорировать" : "Игнорировать в лентах";
  return (
    <Button variant={compact ? "text" : "secondary"} disabled={preferences.pending}
      aria-label={`${label} #${tag}`} title={label} onClick={() => void preferences.save(tag, !ignored)}>
      {compact ? <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        strokeWidth="2" strokeLinecap="round" aria-hidden="true">
        <path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z" />
        <circle cx="12" cy="12" r="3" />
        {!ignored && <path d="M3 3l18 18" />}
      </svg> : label}
    </Button>
  );
}
