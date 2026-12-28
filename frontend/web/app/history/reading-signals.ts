import { invalidateSession, onSessionChange } from "../account-changes";
import { serverTime, synchronizeTime } from "../server-time";

type ReadingEvent = { postId: string; kind: "viewed" | "seen"; at: string };
type Pending = { event: ReadingEvent; tick: number; corrected: boolean };

let active: ReturnType<typeof createQueue> | undefined;

// Одна очередь на вкладку. Переход по ссылке не прерывает повторы, смена сессии отменяет их.
export function readingSignals(userId: string) {
  if (active?.owner !== userId) {
    active?.stop();
    active = createQueue(userId);
  }
  return active;
}

function createQueue(owner: string) {
  const pending = new Map<string, Pending>();
  let timer: number | undefined;
  let sending = false;
  let stopped = false;
  let delay = 1000;
  const unsubscribe = onSessionChange(stop);

  function stop() {
    stopped = true;
    window.clearTimeout(timer);
    pending.clear();
    unsubscribe();
    if (active?.owner === owner) active = undefined;
  }

  function schedule(ms: number) {
    if (!sending && !stopped && pending.size && timer === undefined)
      timer = window.setTimeout(flush, ms);
  }

  async function flush(): Promise<void> {
    if (sending || stopped || !pending.size) return;
    window.clearTimeout(timer);
    timer = undefined;
    sending = true;
    const batch = Array.from(pending.values()).slice(0, 50);
    try {
      const response = await fetch("/api/reading-history", {
        method: "POST", headers: { "Content-Type": "application/json" }, keepalive: true,
        body: JSON.stringify({ expectedUserId: owner, events: batch.map(item => item.event) }),
      });
      if (stopped) return;
      if (response.status === 401 || response.status === 409) {
        stop();
        invalidateSession();
        return;
      }
      if (response.status === 400) {
        const problem = await response.json().catch(() => null);
        if (stopped) return;
        // API отверг весь пакет. Однократно восстанавливаем время каждого факта по его смещению.
        if (problem?.code === "clock_skew" && !batch.some(item => item.corrected) &&
            synchronizeTime(problem.serverTime)) {
          for (const item of batch) {
            item.event.at = serverTime(item.tick);
            item.corrected = true;
          }
          sending = false;
          return flush();
        }
      } else if (response.status !== 204) throw new Error();

      for (const item of batch)
        if (pending.get(item.event.postId) === item) pending.delete(item.event.postId);
      delay = 1000;
      sending = false;
      schedule(0);
    } catch {
      sending = false;
      schedule(delay);
      delay = Math.min(delay * 2, 30000);
    }
  }

  function record(postId: string, kind: ReadingEvent["kind"]) {
    if (stopped || (kind === "seen" && pending.has(postId))) return;
    const tick = performance.now();
    pending.set(postId, { event: { postId, kind, at: serverTime(tick) }, tick, corrected: false });
    schedule(100);
  }

  return { owner, record, flush, stop };
}
