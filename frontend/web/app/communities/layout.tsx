import type { ReactNode } from "react";
import { SiteHeader } from "../site-header";

export default function CommunitiesLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <SiteHeader />
      <main className="registration">
        <article className="card community">{children}</article>
      </main>
    </>
  );
}
