import { serverTime } from "../server-time";

type ReadingEvent = { postId: string; kind: "viewed" | "seen"; at: string };

// Общий предел для всех лент и открытий постов в этой вкладке, включая переходы Next.js.
let inFlight = 0;

async function send(expectedUserId: string, events: ReadingEvent[]) {
  if (inFlight >= 2) return;
  inFlight++;
  const request = new AbortController();
  const timeout = window.setTimeout(() => request.abort(), 5000);
  try {
    await fetch("/api/reading-history", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ expectedUserId, events }),
      priority: "low",
      signal: request.signal,
    });
  } catch {
    // Потеря отметки допустима. Нет повторов, обновления ленты или сброса сессии.
  } finally {
    window.clearTimeout(timeout);
    inFlight--;
  }
}

// Короткий буфер только для объединения событий одной страницы до отправки.
export function readingSignals(expectedUserId: string) {
  const batch = new Map<string, ReadingEvent>();
  let timer: number | undefined;

  function flush() {
    window.clearTimeout(timer);
    timer = undefined;
    if (!batch.size) return;
    void send(expectedUserId, Array.from(batch.values()));
    batch.clear();
  }

  function record(postId: string, kind: ReadingEvent["kind"]) {
    if (kind === "seen" && batch.has(postId)) return;
    batch.set(postId, { postId, kind, at: serverTime() });
    if (batch.size === 50) flush();
    else timer ??= window.setTimeout(flush, 100);
  }

  return { record, flush };
}
