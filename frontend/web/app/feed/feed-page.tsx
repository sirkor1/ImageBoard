import { ActionLink } from "../../components/ui/controls";
import { feedTitles, SiteHeader } from "../site-header";
import { VoteProvider } from "../voting/votes";
import { FeedList } from "./feed-list";

export function FeedPage({ feed }: { feed: keyof typeof feedTitles }) {
  return (
    <>
      <SiteHeader feed={feed} />
      <main className="feed">
        <div className="feed-heading">
          <h1>{feedTitles[feed]}</h1>
          <ActionLink href="/posts/new">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
              strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="m15 5 4 4M4 20l5-1L21 7a2.83 2.83 0 0 0-4-4L5 15z" />
            </svg>
            Написать пост
          </ActionLink>
        </div>
        <VoteProvider>
          <FeedList url={`/api/feed/${feed}`} />
        </VoteProvider>
      </main>
    </>
  );
}
