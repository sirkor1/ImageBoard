import type { Metadata } from "next";
import { CommunityForm } from "./community-form";

export const metadata: Metadata = { title: "Создать сообщество" };

export default function NewCommunityPage() {
  return (
    <>
      <h1>Создать сообщество</h1>
      <CommunityForm />
    </>
  );
}
