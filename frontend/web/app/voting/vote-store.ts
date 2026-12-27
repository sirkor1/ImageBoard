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

  confirmViewer(viewer: string | null) {
    if (this.viewer !== undefined && this.viewer !== viewer) {
      this.refresh();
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
  private queued = new Set<string>();
  private requests = new AbortController();

  constructor(readonly kind: Kind, private page: VotePage) {}

  subscribe(id: string, notify: () => void) {
    this.listeners.set(id, notify);
    if (!this.states.has(id)) this.schedule(id);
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
    this.requests.abort();
    this.queued.clear();
    this.states.clear();
    this.requests = new AbortController();
  }

  reload() {
    for (const id of this.listeners.keys()) this.schedule(id);
  }

  retry() {
    for (const id of this.listeners.keys()) {
      if (this.get(id) === "failed") this.schedule(id);
    }
  }

  private schedule(id: string) {
    this.update(id, "loading");
    this.queued.add(id);
    if (this.queued.size !== 1) return;
    // Все строки, смонтированные в одном проходе React, запрашиваются вместе.
    queueMicrotask(() => {
      const ids = [...this.queued];
      this.queued.clear();
      for (let start = 0; start < ids.length; start += 50) {
        void this.read(ids.slice(start, start + 50), this.requests.signal);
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
        this.update(id, item ? { ...item, viewerId: body.viewerId } : "missing");
      }
    } catch {
      if (!signal.aborted) for (const id of ids) this.update(id, "failed");
    }
  }

  async vote(id: string, choice: Choice) {
    const current = this.get(id);
    if (typeof current === "string" || !current.viewerId || current.pending) return;
    const { signal } = this.requests;
    const next = { ...current, choice, score: current.score + choice - current.choice, error: undefined };
    this.update(id, { ...next, pending: true });
    try {
      const response = await fetch(`/api/votes/${this.kind}/${id}`, {
        method: "PUT", signal, body: JSON.stringify({ value: choice }),
        headers: { "Content-Type": "application/json", "X-Expected-User-Id": current.viewerId },
      });
      if (signal.aborted) return;
      if (response.status === 202) return this.update(id, next);
      if (response.status === 401 || response.status === 409) return this.page.refresh();
      this.update(id, { ...current, error: "Голос не принят. Попробуйте ещё раз." });
    } catch {
      if (!signal.aborted) this.update(id, { ...current, error: "Не удалось подтвердить голос. Обновите страницу." });
    }
  }
}
