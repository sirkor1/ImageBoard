import Link from "next/link";
import { HeaderAccountLink } from "./header-account";

export const feedTitles = { fresh: "Свежее", hot: "Горячее" };

export function SiteHeader({ showAccount = true, feed }: { showAccount?: boolean; feed?: keyof typeof feedTitles }) {
  return (
    <header className="site-header">
      <Link href="/feed/hot" className="brand">
        <svg viewBox="0 0 36 36" width="32" height="32" aria-hidden="true">
          <path fill="currentColor" d="M2 8a6 6 0 0 1 6-6h20a6 6 0 0 1 6 6v15a6 6 0 0 1-6 6H17L8 35v-6a6 6 0 0 1-6-6Z" />
          <path fill="var(--page)" d="M8 22l7-9 5 6 3-4 5 7H8Zm19-12a3 3 0 1 1-6 0 3 3 0 1 1 6 0" />
        </svg>
        ImageBoard
      </Link>
      <nav aria-label="Основная навигация">
        <Link href="/feed/fresh" aria-current={feed === "fresh" ? "page" : undefined}>{feedTitles.fresh}</Link>
        <Link href="/feed/hot" aria-current={feed === "hot" ? "page" : undefined}>{feedTitles.hot}</Link>
        {showAccount && <HeaderAccountLink />}
      </nav>
    </header>
  );
}
