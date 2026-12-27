"use client";

import { Button, Message } from "../../../components/ui/controls";
import { useEffect, useState } from "react";
import { isCommunity, type Community } from "../community";
import { MembershipPanel } from "./membership-panel";
import { FeedList } from "../../feed/feed-list";
import { VoteProvider } from "../../voting/votes";

export function CommunityPanel({ id }: { id: string }) {
  const [result, setResult] = useState<Community | "loading" | "missing" | "failed">("loading");

  useEffect(() => {
    if (result !== "loading") return;
    const request = new AbortController();

    async function readCommunity() {
      try {
        const response = await fetch(`/api/communities/${encodeURIComponent(id)}`, {
          credentials: "omit",
          cache: "no-store",
          signal: request.signal,
        });
        if (response.status === 404) {
          setResult("missing");
        } else if (response.status === 200) {
          const body: unknown = await response.json();
          if (!request.signal.aborted) setResult(isCommunity(body, id) ? body : "failed");
        } else {
          setResult("failed");
        }
      } catch {
        if (!request.signal.aborted) setResult("failed");
      }
    }

    void readCommunity();
    return () => request.abort();
  }, [id, result]);

  if (result === "missing") return <h1>Сообщество не найдено</h1>;
  if (result === "failed") {
    return (
      <>
        <Message kind="error">Не удалось загрузить сообщество.</Message>
        <Button variant="secondary" onClick={() => setResult("loading")}>Попробовать ещё раз</Button>
      </>
    );
  }

  return (
    <>
      {result === "loading" ? <Message>Загружаем сообщество…</Message> : (
        <>
          <h1 dir="auto">{result.name}</h1>
          <h2>Правила сообщества</h2>
          <p className="reading-text" dir="auto">{result.rules}</p>
        </>
      )}
      <MembershipPanel id={id} confirmed={result !== "loading"} />
      <VoteProvider>
        <FeedList url={`/api/posts/community/${id}`} communityId={id} confirmed={result !== "loading"} />
      </VoteProvider>
    </>
  );
}
