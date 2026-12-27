import { notFound } from "next/navigation";
import { FeedList } from "../../feed/feed-list";
import { SiteHeader } from "../../site-header";
import { VoteProvider } from "../../voting/votes";
import { IgnoreButton, TagPreferences } from "../preferences";
import { isTagKey, tagKey } from "../tag-key";

export default async function TagPage({ params }: { params: Promise<{ key: string }> }) {
  const segment = (await params).key;
  let key: string | null;
  try {
    const decoded = decodeURIComponent(segment);
    key = isTagKey(decoded) ? decoded : tagKey(decoded);
  } catch {
    notFound();
  }
  if (!key) notFound();
  return (
    <>
      <SiteHeader />
      <main className="feed">
        <TagPreferences key={key}>
          <div className="feed-heading"><h1><bdi>#{key}</bdi></h1><IgnoreButton tag={key} /></div>
          <VoteProvider>
            <FeedList url={`/api/posts/by-tag?tag=${encodeURIComponent(key)}`} tag={key} />
          </VoteProvider>
        </TagPreferences>
      </main>
    </>
  );
}
