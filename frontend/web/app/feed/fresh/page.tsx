import type { Metadata } from "next";
import Link from "next/link";
import { SiteHeader } from "../../site-header";
import { FreshFeed } from "./fresh-feed";

export const metadata: Metadata = { title: "Свежее" };

export default function FreshPage() {
  return (
    <>
      <SiteHeader fresh />
      <main className="feed">
        <div className="feed-heading">
          <h1>Свежее</h1>
          <Link href="/posts/new">Написать пост</Link>
        </div>
        <FreshFeed />
      </main>
    </>
  );
}
