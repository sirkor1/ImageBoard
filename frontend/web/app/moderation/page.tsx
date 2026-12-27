import type { Metadata } from "next";
import { SiteHeader } from "../site-header";
import { ReportQueue } from "./report-queue";

export const metadata: Metadata = { title: "Очередь жалоб", robots: { index: false } };

export default function ModerationPage() {
  return (
    <>
      <SiteHeader />
      <main className="feed">
        <h1>Очередь жалоб</h1>
        <ReportQueue />
      </main>
    </>
  );
}
