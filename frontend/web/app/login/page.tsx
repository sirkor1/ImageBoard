import type { Metadata } from "next";
import { SessionPanel } from "./session-panel";

export const metadata: Metadata = { title: "Вход" };

export default function LoginPage() {
  return (
    <>
      <header className="site-header">ImageBoard</header>
      <main className="registration">
        <SessionPanel />
      </main>
    </>
  );
}
