import { useCallback, useEffect, useState } from "react";

// Восстановление документа из кеша истории отличается от обычного переключения вкладок.
export function useRefreshOnRestore(refresh: () => void) {
  useEffect(() => {
    function onPageShow(event: PageTransitionEvent) {
      if (event.persisted) refresh();
    }
    window.addEventListener("pageshow", onPageShow);
    return () => window.removeEventListener("pageshow", onPageShow);
  }, [refresh]);
}

// Для списка публикаций и формы создания поста сохраняем проверку при смене вкладки.
export function useRefreshOnReturn(refresh: () => void) {
  useRefreshOnRestore(refresh);
  useEffect(() => {
    function onReturn() {
      if (document.visibilityState === "visible") refresh();
    }
    document.addEventListener("visibilitychange", onReturn);
    return () => document.removeEventListener("visibilitychange", onReturn);
  }, [refresh]);
}

type ReadResult<T> = T | "loading" | "missing" | "failed";
type ReadState<T> = { result: ReadResult<T>; attempt: number };

function reload<T>({ attempt }: ReadState<T>): ReadState<T> {
  return { result: "loading", attempt: attempt + 1 };
}

export function usePostRead<T extends object>(url: string, id: string, validate: (value: unknown, id: string) => value is T) {
  const [{ result, attempt }, setRead] = useState<ReadState<T>>({ result: "loading", attempt: 0 });
  const refresh = useCallback(() => setRead(reload<T>), []);

  const update = useCallback((change?: (current: T) => T) => {
    setRead(current => {
      if (current.result === "missing") return current;
      // GET до фиксации POST мог вернуть старые данные или ошибку. Повторяем только чтение.
      if (!change || typeof current.result === "string") return reload(current);
      return { ...current, result: change(current.result) };
    });
  }, []);

  useRefreshOnRestore(refresh);

  useEffect(() => {
    const request = new AbortController();
    function complete(result: ReadResult<T>) {
      if (request.signal.aborted) return;
      setRead(current => current.attempt === attempt ? { result, attempt } : current);
    }
    async function read() {
      try {
        const response = await fetch(url, { cache: "no-store", signal: request.signal });
        if (response.status === 404 || response.status === 403) return complete("missing");
        if (response.status !== 200) return complete("failed");
        const body: unknown = await response.json();
        if (!request.signal.aborted) complete(validate(body, id) ? body : "failed");
      } catch {
        complete("failed");
      }
    }

    void read();
    return () => request.abort();
  }, [url, id, attempt, validate]);

  return { result, refresh, update };
}
