import Link from "next/link";
import type { ReactNode } from "react";

export default function CommunitiesLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <header className="site-header community-header">
        ImageBoard
        <Link href="/login">Мой аккаунт</Link>
      </header>
      <main className="registration">
        <article className="card community">{children}</article>
      </main>
    </>
  );
}
