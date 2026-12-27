import Link from "next/link";

export function PostTags({ tags }: { tags?: string[] }) {
  if (!tags?.length) return null;
  return (
    <div className="tags">
      {tags.map(key => <Link key={key} href={`/tags/${encodeURIComponent(key)}`}><bdi>#{key}</bdi></Link>)}
    </div>
  );
}
