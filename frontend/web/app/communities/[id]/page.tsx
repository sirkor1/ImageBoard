import type { Metadata } from "next";
import { CommunityPanel } from "./community-panel";

export const metadata: Metadata = { title: "Сообщество" };

export default async function CommunityPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <CommunityPanel key={id} id={id} />;
}
