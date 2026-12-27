import type { Metadata } from "next";
import { feedTitles } from "../../site-header";
import { FeedPage } from "../feed-page";

export const metadata: Metadata = { title: feedTitles.fresh };

export default function FreshPage() {
  return <FeedPage feed="fresh" />;
}
