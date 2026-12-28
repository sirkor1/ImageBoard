import { invalidateSession } from "../account-changes";

type ReadingEvent = { postId: string; kind: "viewed" | "seen"; at: string };

// Очередь живёт только в памяти вкладки. При повторе не подменяем время или владельца.
export function readingSignals(expectedUserId: string) {
  const pending = new Map<string, ReadingEvent>();
  let timer: number | undefined;
  let sending = false;
  let stopped = false;
  let closed = false;
  let delay = 1000;

  function schedule(ms: number) {
    if (!sending && !stopped && pending.size && timer === undefined)
      timer = window.setTimeout(flush, ms);
  }

  async function flush() {
    window.clearTimeout(timer);
    timer = undefined;
    if (sending || stopped || !pending.size) return;
    sending = true;
    const events = Array.from(pending.values()).slice(0, 50);
    try {
      const response = await fetch("/api/reading-history", {
        method: "POST", headers: { "Content-Type": "application/json" }, keepalive: true,
        body: JSON.stringify({ expectedUserId, events }),
      });
      if (response.status === 401 || response.status === 409) {
        stopped = true;
        if (!closed) invalidateSession();
        return;
      }
      if (response.status !== 204 && response.status !== 400) throw new Error();
      for (const event of events)
        if (pending.get(event.postId) === event) pending.delete(event.postId);
      delay = 1000;
      sending = false;
      schedule(0);
    } catch {
      sending = false;
      if (!closed || delay <= 4000) schedule(delay);
      delay = Math.min(delay * 2, 30000);
    }
  }

  function record(postId: string, kind: ReadingEvent["kind"]) {
    if (stopped || (kind === "seen" && pending.has(postId))) return;
    pending.set(postId, { postId, kind, at: new Date().toISOString() });
    schedule(100);
  }

  function close() {
    closed = true;
    void flush();
  }

  return { record, flush, close };
}
