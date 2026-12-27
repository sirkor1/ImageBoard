import { notFound } from "next/navigation";
import type { Metadata } from "next";
import { isUuid } from "../../api-values";
import { PostPanel } from "./post-panel";

export const metadata: Metadata = { title: "Пост" };

export default async function PostPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!isUuid(id)) notFound();
  return <PostPanel key={id} id={id} />;
}
