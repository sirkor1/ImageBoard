import Link from "next/link";

export function SiteHeader({ showAccount = true }: { showAccount?: boolean }) {
  return (
    <header className="site-header community-header">
      ImageBoard
      <nav aria-label="Основная навигация">
        <Link href="/feed/fresh">Свежее</Link>
        {showAccount && <Link href="/login">Мой аккаунт</Link>}
      </nav>
    </header>
  );
}
