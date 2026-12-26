import type { Metadata } from "next";
import { SiteHeader } from "../site-header";
import { SessionPanel } from "./session-panel";

export const metadata: Metadata = { title: "Вход" };

export default function LoginPage() {
  return (
    <>
      <SiteHeader showAccount={false} />
      <main className="registration">
        <SessionPanel />
      </main>
    </>
  );
}
