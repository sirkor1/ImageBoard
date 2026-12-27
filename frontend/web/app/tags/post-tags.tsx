import { IgnoreButton } from "./preferences";
import Link from "next/link";

export function PostTags({ tags }: { tags?: string[] }) {
  if (!tags?.length) return null;
  return (
    <div className="tags">
      {tags.map(key => <span className="tag" key={key}>
        <Link href={`/tags/${encodeURIComponent(key)}`}><bdi>#{key}</bdi></Link>
        <IgnoreButton tag={key} compact />
      </span>)}
    </div>
  );
}
