import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useRefreshOnRestore } from "../use-post-read";
import { insertComments, isComment, mergeItems, parsePage, type Comment, type Level, type Levels } from "./comment-data";

type State = { result: Levels | "loading" | "failed" | "missing"; attempt: number };
export type CommentTarget = { id: string; action: "focus" | "expand" };
function reload({ attempt }: State): State {
  return { result: "loading", attempt: attempt + 1 };
}

async function readPage(url: string, parent: Comment | null, cursor: string | undefined, signal: AbortSignal) {
  const params = new URLSearchParams();
  if (parent) params.set("parentId", parent.id);
  if (cursor) params.set("cursor", cursor);
  try {
    const response = await fetch(url + "/page" + (params.size ? "?" + params : ""), { cache: "no-store", signal });
    if (response.status === 403 || response.status === 404) return "missing";
    if (response.status !== 200) return "failed";
    return parsePage(await response.json(), parent, cursor) ?? "failed";
  } catch {
    return "failed";
  }
}

// Только для ссылки на ещё не загруженную реплику. Проверяем весь путь до добавления в дерево.
async function readPath(url: string, id: string, known: Map<string, Comment>, signal: AbortSignal) {
  const path: Comment[] = [];
  const seen = new Set<string>();
  let current: string | null = id;
  while (current && !known.has(current)) {
    const response: Response = await fetch(url + "/context?commentId=" + current, { cache: "no-store", signal });
    if (response.status !== 200) return null;
    const batch: unknown = await response.json();
    if (!Array.isArray(batch) || !batch.length || batch.length > 50) return null;
    for (const item of batch) {
      const child = path.at(-1);
      if (!isComment(item) || item.id !== current || (child && child.depth !== item.depth + 1)) return null;
      const existing = known.get(item.id);
      if (existing && (existing.parentId !== item.parentId || existing.depth !== item.depth)) return null;
      path.push(item);
      seen.add(item.id);
      current = item.parentId;
      if (current && seen.has(current)) return null;
    }
  }
  if (current && path.at(-1)?.depth !== known.get(current)!.depth + 1) return null;
  return path.reverse();
}

export function useCommentPages(url: string) {
  const [{ result, attempt }, setRead] = useState<State>({ result: "loading", attempt: 0 });
  const refresh = useCallback(() => setRead(reload), []);
  const [target, setTarget] = useState<CommentTarget>();
  const focusId = target?.id;
  const onHandled = useCallback(() => setTarget(undefined), []);
  const [failedTarget, setFailedTarget] = useState<string>();
  const pending = useRef(new Map<string | null, AbortController>());
  const levels = result instanceof Map ? result : undefined;
  const byId = useMemo(() => {
    if (!levels) return;
    const items = new Map<string, Comment>();
    for (const level of levels.values()) for (const item of level.items) items.set(item.id, item);
    return items;
  }, [levels]);
  // Пока шёл GET, новые ID могли появиться в другой ветке или в ответе POST.
  const known = useRef(byId);
  useLayoutEffect(() => { known.current = byId; }, [byId]);

  useRefreshOnRestore(refresh);
  useEffect(() => {
    const request = new AbortController();
    const requests = pending.current;
    void readPage(url, null, undefined, request.signal).then(page => {
      if (request.signal.aborted) return;
      const next = typeof page === "string" ? page : new Map([[null, page]]);
      setRead(current => current.attempt === attempt ? { result: next, attempt } : current);
    });
    return () => {
      request.abort();
      for (const controller of requests.values()) controller.abort();
      requests.clear();
    };
  }, [url, attempt]);

  useEffect(() => {
    if (!focusId || !byId || byId.has(focusId)) return;
    const request = new AbortController();
    void readPath(url, focusId, byId, request.signal).catch(() => null).then(path => {
      if (request.signal.aborted) return;
      if (!path) {
        setFailedTarget(focusId);
        setTarget(undefined);
        return;
      }
      setRead(current => current.result instanceof Map && current.attempt === attempt
        ? { ...current, result: insertComments(current.result, path) } : current);
    });
    return () => request.abort();
  }, [url, focusId, byId, attempt]);

  const focus = useCallback((id?: string) => {
    setFailedTarget(undefined);
    setTarget(id ? { id, action: "focus" } : undefined);
  }, []);

  const load = useCallback(async (parent: Comment | null, previous?: Level, trigger?: HTMLButtonElement) => {
    const id = parent?.id ?? null;
    if (pending.current.has(id) || previous?.nextCursor === null) return;
    const request = new AbortController();
    pending.current.set(id, request);

    function change(update: (level: Level) => Level) {
      setRead(current => {
        if (current.attempt !== attempt || !(current.result instanceof Map)) return current;
        const level = current.result.get(id) ?? { items: [] };
        return { ...current, result: new Map(current.result).set(id, update(level)) };
      });
    }

    // Повтор после ошибки должен использовать курсор этого запроса, даже при перечитывании с начала.
    change(level => ({ ...level, nextCursor: previous?.nextCursor, state: "loading" }));
    const page = await readPage(url, parent, previous?.nextCursor, request.signal);
    if (request.signal.aborted) return;
    pending.current.delete(id);
    if (page === "missing") return refresh();
    if (page === "failed" || page.items.some(item => {
      const existing = known.current?.get(item.id);
      return existing && existing.parentId !== id;
    })) return change(level => ({ ...level, state: "failed" }));
    change(level => ({ ...page, items: mergeItems(level.items, page.items) }));
    if (trigger === document.activeElement && trigger.getAttribute("aria-expanded") !== "false") {
      const first = page.items.find(item => !known.current?.has(item.id));
      focus(first?.id ?? previous?.items.at(-1)?.id ?? parent?.id);
    }
  }, [attempt, url, refresh, focus]);

  const saved = useCallback((value: Comment | undefined, parent: Comment | null, id?: string) => {
    const previous = id ? known.current?.get(id) : undefined;
    if (previous && value && previous.parentId !== value.parentId) return refresh();
    // POST мог завершиться уже после восстановления документа из кеша истории.
    setRead(current => {
      if (current.result === "missing") return current;
      if (typeof current.result === "string" || (!value && !id && !parent)) return reload(current);
      if (!value) return current;
      if (parent && !current.result.get(parent.parentId)?.items.some(item => item.id === parent.id)) return current;
      return { ...current, result: insertComments(current.result, [value], parent ?? undefined) };
    });
    if (!value && !id && parent) {
      // Без ID нельзя отличить новую реплику от уже существующих. Раскрываем ветку без смены фокуса.
      setFailedTarget(undefined);
      setTarget({ id: parent.id, action: "expand" });
      // Начатое до POST чтение может ещё не видеть сохранённый ответ.
      pending.current.get(parent.id)?.abort();
      pending.current.delete(parent.id);
      void load(parent);
    } else focus(id);
  }, [focus, load, refresh]);

  const markDeleted = useCallback((item: Comment) => {
    setRead(current => {
      if (typeof current.result === "string") return current.result === "loading" ? reload(current) : current;
      const level = current.result.get(item.parentId);
      if (!level?.items.some(existing => existing.id === item.id)) return current;
      return { ...current, result: insertComments(current.result, [item]) };
    });
  }, []);

  return { result, levels, byId, load, refresh, saved, markDeleted, target, focus, onHandled, failedTarget };
}
