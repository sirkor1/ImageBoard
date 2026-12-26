import { useCallback, useEffect, useRef, useState } from "react";

// Повторно проверяем сессию или видимость постов после возврата во вкладку или из кеша навигации.
export function useRefreshOnReturn(refresh: () => void) {
  useEffect(() => {
    function onReturn() {
      if (document.visibilityState === "visible") refresh();
    }
    function onPageShow(event: PageTransitionEvent) {
      if (event.persisted) refresh();
    }
    document.addEventListener("visibilitychange", onReturn);
    window.addEventListener("pageshow", onPageShow);
    return () => {
      document.removeEventListener("visibilitychange", onReturn);
      window.removeEventListener("pageshow", onPageShow);
    };
  }, [refresh]);
}

export function usePostRead<T extends object>(url: string, id: string, validate: (value: unknown, id: string) => value is T) {
  const [result, setResult] = useState<T | "loading" | "missing" | "failed">("loading");
  const [attempt, setAttempt] = useState(0);
  const reading = useRef(true);
  const refresh = useCallback(() => {
    reading.current = true;
    setResult("loading");
    setAttempt(value => value + 1);
  }, []);

  const update = useCallback((change: (current: T) => T) => {
    // При возврате на вкладку GET мог начаться до фиксации POST. Проверяем доступ и данные заново.
    if (reading.current) return refresh();
    setResult(current => typeof current === "object" ? change(current) : current);
  }, [refresh]);

  useRefreshOnReturn(refresh);

  useEffect(() => {
    reading.current = true;
    const request = new AbortController();
    async function read() {
      try {
        const response = await fetch(url, { cache: "no-store", signal: request.signal });
        const body: unknown = response.status === 200 ? await response.json() : null;
        if (request.signal.aborted) return;
        if (response.status === 404 || response.status === 403) return setResult("missing");
        setResult(validate(body, id) ? body : "failed");
      } catch {
        if (!request.signal.aborted) setResult("failed");
      } finally {
        if (!request.signal.aborted) reading.current = false;
      }
    }

    void read();
    return () => request.abort();
  }, [url, id, attempt, validate]);

  return { result, refresh, update };
}
