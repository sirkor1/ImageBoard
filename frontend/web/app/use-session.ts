"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { onSessionChange } from "./account-changes";
import { synchronizeTime } from "./server-time";
import { hasContent, isUuid } from "./api-values";

export const sessionUrl = "/api/identity/session";
type Session = { userId: string; username: string };
type Result = Session | null | "failed";
type State = { session: Result | "loading"; lastUserId?: string | null; signal?: AbortSignal };

export function parseSession(value: unknown): Session | undefined {
  if (!value || typeof value !== "object" || !("userId" in value) || !("username" in value)) return;
  if (isUuid(value.userId) && hasContent(value.username)) {
    return { userId: value.userId.toLowerCase(), username: value.username };
  }
}

export async function readSession(signal: AbortSignal): Promise<Result> {
  try {
    const response = await fetch(sessionUrl, { cache: "no-store", signal });
    if (response.status === 401) return null;
    if (response.status === 200) {
      if (!signal.aborted) synchronizeTime(response.headers.get("X-Server-Time"));
      return parseSession(await response.json()) ?? "failed";
    }
  } catch {
    // Отменённое чтение отбрасывает вызывающий экран.
  }
  return "failed";
}

export function useSession(enabled = true) {
  const [state, setState] = useState<State>({ session: "loading" });
  const active = useRef<AbortController | null>(null);

  const update = useCallback((session: Result, signal: AbortSignal) => {
    // Последний UUID сохраняет черновик до ответа. Доступ даёт только подтверждённая сессия.
    setState(previous => ({
      session,
      signal,
      lastUserId: session === "failed" ? previous.lastUserId : session?.userId ?? null,
    }));
  }, []);

  const [attempt, setAttempt] = useState(0);
  const refresh = useCallback(() => {
    active.current?.abort();
    setState(previous => ({ ...previous, session: "loading", signal: undefined }));
    setAttempt(value => value + 1);
  }, []);

  useEffect(() => {
    if (!enabled) return;
    const request = new AbortController();
    active.current = request;
    void readSession(request.signal).then(result => {
      if (!request.signal.aborted) update(result, request.signal);
    });
    return () => request.abort();
  }, [attempt, enabled, update]);

  useEffect(() => enabled ? onSessionChange(refresh) : undefined, [enabled, refresh]);

  return { ...state, refresh, update };
}
