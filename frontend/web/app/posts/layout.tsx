import type { ReactNode } from "react";
import { SiteHeader } from "../site-header";

export default function PostsLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <SiteHeader />
      <main className="registration">
        <article className="card post">{children}</article>
      </main>
    </>
  );
}
