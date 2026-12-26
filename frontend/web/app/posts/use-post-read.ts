import { useCallback, useEffect, useState } from "react";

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

export function usePostRead<T>(url: string, id: string, validate: (value: unknown, id: string) => value is T) {
  const [result, setResult] = useState<T | "loading" | "missing" | "failed">("loading");
  const [attempt, setAttempt] = useState(0);
  const refresh = useCallback(() => {
    setResult("loading");
    setAttempt(value => value + 1);
  }, []);

  useRefreshOnReturn(refresh);

  useEffect(() => {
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
      }
    }

    void read();
    return () => request.abort();
  }, [url, id, attempt, validate]);

  return { result, refresh };
}
