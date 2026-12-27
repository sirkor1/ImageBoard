export function PostTags({ tags }: { tags?: string[] }) {
  if (!tags?.length) return null;
  return (
    <div className="tags">
      {tags.map(key => <bdi key={key}>#{key}</bdi>)}
    </div>
  );
}
