import { serverTime } from "../server-time";

type ReadingEvent = { postId: string; kind: "viewed" | "seen"; at: string };

// Короткий буфер только для объединения событий одной страницы до отправки.
export function readingSignals(expectedUserId: string) {
  const batch = new Map<string, ReadingEvent>();
  let timer: number | undefined;

  function flush() {
    window.clearTimeout(timer);
    timer = undefined;
    if (!batch.size) return;
    const events = Array.from(batch.values());
    batch.clear();
    // Потеря отметки допустима. Ответ не должен сбрасывать сессию или перезагружать ленту.
    void fetch("/api/reading-history", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ expectedUserId, events }),
      keepalive: true,
      priority: "low",
    }).catch(() => {});
  }

  function record(postId: string, kind: ReadingEvent["kind"]) {
    if (kind === "seen" && batch.has(postId)) return;
    batch.set(postId, { postId, kind, at: serverTime() });
    if (batch.size === 50) flush();
    else timer ??= window.setTimeout(flush, 100);
  }

  return { record, flush };
}
