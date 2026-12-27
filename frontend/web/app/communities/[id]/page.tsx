import { isUuid } from "../../api-values";
import type { Metadata } from "next";
import { CommunityPanel } from "./community-panel";

export const metadata: Metadata = { title: "Сообщество" };

export default async function CommunityPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!isUuid(id)) return <h1>Сообщество не найдено</h1>;
  return <CommunityPanel key={id} id={id} />;
}
