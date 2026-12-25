import type { Metadata } from "next";
import { ProfilePanel } from "./profile-panel";

export const metadata: Metadata = { title: "Профиль пользователя" };

export default async function ProfilePage({ params }: { params: Promise<{ userId: string }> }) {
  const { userId } = await params;
  return (
    <>
      <header className="site-header">ImageBoard</header>
      <main className="registration">
        <ProfilePanel key={userId} userId={userId} />
      </main>
    </>
  );
}
