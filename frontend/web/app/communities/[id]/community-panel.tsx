"use client";

import { useEffect, useState } from "react";
import { isCommunity, type Community } from "../community";
import { MembershipPanel } from "./membership-panel";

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
          setResult(isCommunity(body, id) ? body : "failed");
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

  if (result === "loading") return <p role="status">Загружаем сообщество…</p>;
  if (result === "missing") return <h1>Сообщество не найдено</h1>;
  if (result === "failed") {
    return (
      <>
        <p role="alert" className="error">Не удалось загрузить сообщество.</p>
        <button type="button" onClick={() => setResult("loading")}>Попробовать ещё раз</button>
      </>
    );
  }

  return (
    <>
      <h1>{result.name}</h1>
      <h2>Правила сообщества</h2>
      <p className="community-rules">{result.rules}</p>
      <MembershipPanel id={result.id} />
    </>
  );
}
