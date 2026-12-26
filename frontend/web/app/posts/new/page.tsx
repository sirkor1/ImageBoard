import type { Metadata } from "next";
import { PostForm } from "./post-form";

export const metadata: Metadata = { title: "Новый пост" };

export default async function NewPostPage({
  searchParams,
}: { searchParams: Promise<{ communityId?: string | string[] }> }) {
  const { communityId } = await searchParams;
  return (
    <>
      <h1>Новый пост</h1>
      <PostForm initialId={typeof communityId === "string" ? communityId : ""} />
    </>
  );
}
