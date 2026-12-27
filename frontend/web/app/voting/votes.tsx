"use client";

import { createContext, useCallback, useContext, useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { Button } from "../../components/ui/controls";
import { Rating } from "../../components/ui/rating";
import { accountChanges } from "../account-changes";
import { useRefreshOnRestore } from "../posts/use-post-read";
import { VoteStore, type Kind } from "./vote-store";

const Votes = createContext<VoteStore | null>(null);

export function VoteProvider({ kind, children }: { kind: Kind; children: ReactNode }) {
  const [store] = useState(() => new VoteStore(kind));
  useRefreshOnRestore(store.refresh);

  useEffect(() => {
    function changed(event: MessageEvent) {
      if (event.data === "session") store.refresh();
    }
    accountChanges?.addEventListener("message", changed);
    return () => {
      accountChanges?.removeEventListener("message", changed);
      store.dispose();
    };
  }, [store]);

  return <Votes.Provider value={store}>{children}</Votes.Provider>;
}

export function Vote({ id }: { id: string }) {
  const store = useContext(Votes)!;
  const key = id.toLowerCase();
  const subscribe = useCallback((notify: () => void) => store.subscribe(key, notify), [store, key]);
  const state = useSyncExternalStore(subscribe, () => store.get(key), () => "loading" as const);
  if (state === "loading") return <span className="rating hint">Рейтинг…</span>;
  if (state === "missing") return null;
  if (state === "failed") return <Button variant="text" onClick={() => store.retry()}>Загрузить рейтинг</Button>;

  return (
    <Rating label={store.kind === "post" ? "Оценка поста" : "Оценка комментария"}
      score={state.score} choice={state.choice} pending={state.pending} error={state.error}
      onVote={state.viewerId ? value => void store.vote(key, value) : undefined} />
  );
}
