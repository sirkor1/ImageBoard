import type { Metadata } from "next";
import { feedTitles } from "../../site-header";
import { FeedPage } from "../feed-page";

export const metadata: Metadata = { title: feedTitles.hot };

export default function HotPage() {
  return <FeedPage feed="hot" />;
}
