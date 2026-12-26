import Link from "next/link";
import type { ComponentProps } from "react";
import { hasContent } from "./api-values";

type Author = { userId: string; displayName: string };
type AuthorLinkProps = Author & Pick<ComponentProps<typeof Link>, "onNavigate" | "ref">;

export function authorLabel(displayName: string) {
  return hasContent(displayName) ? displayName : "Профиль автора";
}

export function AuthorLink({ userId, displayName, onNavigate, ref }: AuthorLinkProps) {
  return (
    <Link href={`/users/${encodeURIComponent(userId)}`} onNavigate={onNavigate} ref={ref}>
      {authorLabel(displayName)}
    </Link>
  );
}
