import Link from "next/link";

export function SiteHeader({ showAccount = true, fresh = false }: { showAccount?: boolean; fresh?: boolean }) {
  return (
    <header className="site-header">
      <span className="brand">
        <svg viewBox="0 0 36 36" width="32" height="32" aria-hidden="true">
          <path fill="currentColor" d="M2 8a6 6 0 0 1 6-6h20a6 6 0 0 1 6 6v15a6 6 0 0 1-6 6H17L8 35v-6a6 6 0 0 1-6-6Z" />
          <path fill="var(--page)" d="M8 22l7-9 5 6 3-4 5 7H8Zm19-12a3 3 0 1 1-6 0 3 3 0 1 1 6 0" />
        </svg>
        ImageBoard
      </span>
      <nav aria-label="Основная навигация">
        <Link href="/feed/fresh" aria-current={fresh ? "page" : undefined}>Свежее</Link>
        {showAccount && <Link href="/login">Мой аккаунт</Link>}
      </nav>
    </header>
  );
}
