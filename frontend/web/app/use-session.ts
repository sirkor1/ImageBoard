"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { accountChanges } from "./account-changes";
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
    if (response.status === 200) return parseSession(await response.json()) ?? "failed";
  } catch {
    // Отменённое чтение отбрасывает вызывающий экран.
  }
  return "failed";
}

export function useSession() {
  const [state, setState] = useState<State>({ session: "loading" });
  const active = useRef<AbortController | null>(null);

  const update = useCallback((session: Result, signal: AbortSignal) => {
    // Последний UUID сохраняет черновик до ответа. Доступ даёт только подтверждённая сессия.
    setState(previous => previous.signal !== signal ? previous : {
      session,
      signal,
      lastUserId: session === "failed" ? previous.lastUserId : session?.userId ?? null,
    });
  }, []);

  const refresh = useCallback(async () => {
    if (active.current?.signal.aborted) return;
    active.current?.abort();
    const request = new AbortController();
    active.current = request;
    setState(previous => ({ ...previous, session: "loading", signal: request.signal }));
    const result = await readSession(request.signal);
    if (!request.signal.aborted) update(result, request.signal);
  }, [update]);

  useEffect(() => {
    function onChange(event: MessageEvent) {
      if (event.data === "session") void refresh();
    }
    active.current = null;
    accountChanges?.addEventListener("message", onChange);
    void refresh();
    return () => {
      active.current?.abort();
      accountChanges?.removeEventListener("message", onChange);
    };
  }, [refresh]);

  return { ...state, refresh, update };
}
