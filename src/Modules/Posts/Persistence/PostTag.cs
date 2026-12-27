namespace ImageBoard.Modules.Posts.Persistence;

internal sealed class PostTag
{
    public Guid PostId { get; init; }
    public required string TagKey { get; init; }
    public int Position { get; init; }
}
