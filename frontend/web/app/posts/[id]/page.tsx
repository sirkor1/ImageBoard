import type { Metadata } from "next";
import { isUuid } from "../../api-values";
import { PostPanel } from "./post-panel";

export const metadata: Metadata = { title: "Пост" };

export default async function PostPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!isUuid(id)) return <h1>Пост недоступен</h1>;
  return <PostPanel key={id} id={id} />;
}
