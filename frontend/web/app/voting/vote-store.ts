import { invalidateSession } from "../account-changes";
import { isUuid } from "../api-values";

export type Kind = "post" | "comment";
type Choice = -1 | 0 | 1;
type Summary = { id: string; score: number; choice: Choice };
type State = "loading" | "failed" | "missing" | (Summary & {
  viewerId: string | null;
  pending?: boolean;
  error?: string;
});

function isSummary(item: unknown): item is Summary {
  return typeof item === "object" && !!item && "id" in item && isUuid(item.id) &&
    "score" in item && Number.isSafeInteger(item.score) &&
    "choice" in item && (item.choice === 0 || item.choice === 1 || item.choice === -1);
}

// Пост и комментарии на одной странице принадлежат одной сессии.
// При её смене отбрасываем и незавершённые ответы прежнего пользователя.
export class VotePage {
  readonly post = new VoteStore("post", this);
  readonly comment = new VoteStore("comment", this);
  private viewer: string | null | undefined;

  // Профиль проверяет сессию при возврате во вкладку. Для того же пользователя
  // оставляем локальный результат 202, включая время, пока список загружается.
  syncSession(viewer: string | null) {
    if (this.viewer !== undefined && this.viewer !== viewer) this.refresh();
    this.viewer = viewer;
  }

  confirmViewer(viewer: string | null) {
    if (this.viewer !== undefined && this.viewer !== viewer) {
      invalidateSession();
      return false;
    }
    this.viewer = viewer;
    return true;
  }

  dispose() {
    this.viewer = undefined;
    this.post.dispose();
    this.comment.dispose();
  }

  refresh = () => {
    this.dispose();
    this.post.reload();
    this.comment.reload();
  };
}

// Храним выбор до ухода со страницы, в том числе при обновлении списка и виртуализации веток.
class VoteStore {
  private states = new Map<string, State>();
  private listeners = new Map<string, () => void>();
  private loadedComments = new Set<string>();
  private queued = new Set<string>();
  private reads = new AbortController();
  private writes = new AbortController();
  private accepted = new Map<string, Choice>();

  constructor(readonly kind: Kind, private page: VotePage) {}

  subscribe(id: string, notify: () => void) {
    this.listeners.set(id, notify);
    if (this.kind === "post" && !this.states.has(id)) this.schedule(id);
    return () => { this.listeners.delete(id); };
  }

  get(id: string): State {
    return this.states.get(id) ?? "loading";
  }

  private update(id: string, state: State) {
    this.states.set(id, state);
    this.listeners.get(id)?.();
  }

  dispose() {
    this.writes.abort();
    this.writes = new AbortController();
    this.accepted.clear();
    this.states.clear();
    this.resetSummaries();
  }

  // Новый список запросит суммы при подписке. Не прерываем отправку голоса.
  resetSummaries() {
    this.reads.abort();
    this.reads = new AbortController();
    this.queued.clear();
    for (const [id, state] of this.states) {
      if (typeof state === "string" || !state.pending) this.states.delete(id);
    }
  }

  // Виртуализация монтирует по одной строке. Запрашиваем всю загруженную
  // страницу комментариев и сохраняем её состав для смены сессии.
  setLoadedComments(ids: Set<string>) {
    this.loadedComments = ids;
    this.reload();
  }

  private ids() {
    return this.kind === "comment" ? this.loadedComments : this.listeners.keys();
  }

  reload() {
    for (const id of this.ids()) if (!this.states.has(id)) this.schedule(id);
  }

  retry() {
    for (const id of this.ids()) {
      if (this.get(id) === "failed") this.schedule(id);
    }
  }

  private schedule(id: string) {
    this.update(id, "loading");
    this.queued.add(id);
    if (this.queued.size !== 1) return;
    // Объединяем новые ID за один проход React.
    queueMicrotask(() => {
      const ids = [...this.queued];
      this.queued.clear();
      for (let start = 0; start < ids.length; start += 50) {
        void this.read(ids.slice(start, start + 50), this.reads.signal);
      }
    });
  }

  private async read(ids: string[], signal: AbortSignal) {
    try {
      const response = await fetch(`/api/votes/${this.kind}/summary`, {
        method: "POST", cache: "no-store", signal,
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids }),
      });
      const body = response.status === 200 ? await response.json() : null;
      if (signal.aborted) return;
      if (!body || !(body.viewerId === null || isUuid(body.viewerId)) ||
        !Array.isArray(body.items) || !body.items.every(isSummary)) throw new Error();
      const items = new Map<string, Summary>();
      for (const item of body.items as Summary[]) {
        const id = item.id.toLowerCase();
        if (!ids.includes(id) || items.has(id) || (!body.viewerId && item.choice !== 0)) throw new Error();
        items.set(id, item);
      }
      if (!this.page.confirmViewer(body.viewerId)) return;
      for (const id of ids) {
        const item = items.get(id);
        if (!item) {
          this.update(id, "missing");
          continue;
        }
        // После 202 запись может ещё ждать обработки. Учитываем только разницу выборов.
        const choice = this.accepted.get(id) ?? item.choice;
        if (choice === item.choice) this.accepted.delete(id);
        this.update(id, { id, viewerId: body.viewerId, choice, score: item.score + choice - item.choice });
      }
    } catch {
      if (!signal.aborted) for (const id of ids) this.update(id, "failed");
    }
  }

  async vote(id: string, choice: Choice) {
    const current = this.get(id);
    if (typeof current === "string" || !current.viewerId || current.pending) return;
    const { signal } = this.writes;
    const next = { ...current, choice, score: current.score + choice - current.choice, error: undefined };
    this.update(id, { ...next, pending: true });
    try {
      const response = await fetch(`/api/votes/${this.kind}/${id}`, {
        method: "PUT", signal, body: JSON.stringify({ value: choice }),
        headers: { "Content-Type": "application/json", "X-Expected-User-Id": current.viewerId },
      });
      if (signal.aborted) return;
      if (response.status === 202) {
        if (this.kind === "post") this.accepted.set(id, choice);
        return this.update(id, next);
      }
      if (response.status === 401 || response.status === 409) {
        invalidateSession();
        return response.status === 401 ? "guest" : undefined;
      }
      this.update(id, { ...current, error: "Голос не принят. Попробуйте ещё раз." });
    } catch {
      if (!signal.aborted) this.update(id, { ...current, error: "Не удалось подтвердить голос. Обновите страницу." });
    }
  }
}
