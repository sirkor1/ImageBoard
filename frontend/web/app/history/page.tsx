import type { Metadata } from "next";
import { ReadingHistory } from "../feed/feed-list";
import { SiteHeader } from "../site-header";
import { VoteProvider } from "../voting/votes";

export const metadata: Metadata = { title: "Просмотренное" };

export default function HistoryPage() {
  return (
    <>
      <SiteHeader />
      <main className="feed">
        <h1>Просмотренное</h1>
        <p className="hint">За последние 30 дней. Сначала те, что вы читали недавно.</p>
        <VoteProvider><ReadingHistory /></VoteProvider>
      </main>
    </>
  );
}
