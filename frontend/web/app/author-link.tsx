import Link from "next/link";

type Author = { userId: string; displayName: string };

export function AuthorLink({ userId, displayName }: Author) {
  return <Link href={`/users/${encodeURIComponent(userId)}`}>{displayName}</Link>;
}
