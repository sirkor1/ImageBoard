import type { Metadata } from "next";
import { SiteHeader } from "../../site-header";
import { ProfilePanel } from "./profile-panel";

export const metadata: Metadata = { title: "Профиль пользователя" };

export default async function ProfilePage({ params }: { params: Promise<{ userId: string }> }) {
  const { userId } = await params;
  return (
    <>
      <SiteHeader showAccount={false} />
      <main className="registration">
        <ProfilePanel key={userId} userId={userId} />
      </main>
    </>
  );
}
