"use client";

import { createContext, useCallback, useContext, useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { Button } from "../../components/ui/controls";
import { Rating } from "../../components/ui/rating";
import { onSessionChange } from "../account-changes";
import { GuestAccess, useGuestPrompt } from "../guest-access";
import { useRefreshOnRestore } from "../posts/use-post-read";
import { VotePage, type Kind } from "./vote-store";

const Votes = createContext<VotePage | null>(null);

export function VoteProvider({ children, viewerId }: { children: ReactNode; viewerId?: string | null }) {
  const [store] = useState(() => new VotePage());
  useRefreshOnRestore(store.refresh);

  useEffect(() => {
    const unsubscribe = onSessionChange(store.refresh);
    return () => {
      unsubscribe();
      store.dispose();
    };
  }, [store]);

  useEffect(() => {
    if (viewerId !== undefined) store.syncSession(viewerId);
  }, [store, viewerId]);

  return <Votes.Provider value={store}><GuestAccess>{children}</GuestAccess></Votes.Provider>;
}

export function useVoteStore(kind: Kind) {
  return useContext(Votes)![kind];
}

export function Vote({ id, kind = "post" }: { id: string; kind?: Kind }) {
  const store = useVoteStore(kind);
  const prompt = useGuestPrompt();
  const key = id.toLowerCase();
  const subscribe = useCallback((notify: () => void) => store.subscribe(key, notify), [store, key]);
  const state = useSyncExternalStore(subscribe, () => store.get(key), () => "loading" as const);
  if (state === "loading") return <span className="rating hint">Рейтинг…</span>;
  if (state === "missing") return null;
  if (state === "failed") return <Button variant="text" onClick={() => store.retry()}>Загрузить рейтинг</Button>;

  function offerLogin(triggerId?: string) {
    prompt({ action: "проголосовать", triggerId });
  }

  return (
    <Rating idPrefix={`vote-${kind}-${key}`} label={store.kind === "post" ? "Оценка поста" : "Оценка комментария"}
      score={state.score} choice={state.choice} pending={state.pending} error={state.error}
      onVote={state.viewerId ? async value => {
        const triggerId = document.activeElement?.id;
        if (await store.vote(key, value) === "guest") offerLogin(triggerId);
      } : undefined}
      onGuestVote={state.viewerId ? undefined : offerLogin} />
  );
}
