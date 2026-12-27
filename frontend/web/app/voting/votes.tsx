"use client";

import { createContext, useCallback, useContext, useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { Button } from "../../components/ui/controls";
import { Rating } from "../../components/ui/rating";
import { accountChanges } from "../account-changes";
import { useRefreshOnRestore } from "../posts/use-post-read";
import { VotePage, type Kind } from "./vote-store";

const Votes = createContext<VotePage | null>(null);

export function VoteProvider({ children }: { children: ReactNode }) {
  const [store] = useState(() => new VotePage());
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

export function Vote({ id, kind = "post" }: { id: string; kind?: Kind }) {
  const store = useContext(Votes)![kind];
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
