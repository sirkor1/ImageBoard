import Link from "next/link";
import type { ComponentProps } from "react";

export function Initial({ name }: { name: string }) {
  return <span aria-hidden="true" className="initial">{Array.from(name)[0]}</span>;
}

const dates = new Intl.DateTimeFormat("ru-RU", { dateStyle: "long", timeStyle: "short" });

export function PostTime({ value }: { value: string }) {
  return <time className="hint" dateTime={value}>{dates.format(new Date(value))}</time>;
}

export function PreviewLink({ preview, ...props }: Pick<ComponentProps<typeof Link>, "href" | "ref" | "onNavigate"> & {
  preview: string;
}) {
  return (
    <Link {...props} className="feed-preview">
      {preview && <span dir="auto">{preview}</span>}
      <span className="open-post">Открыть пост
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
          strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M4 12h16m-7-7 7 7-7 7" />
        </svg>
      </span>
    </Link>
  );
}
