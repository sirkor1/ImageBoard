namespace ImageBoard.Modules.Users.Persistence;

internal sealed class IgnoredTag
{
    public Guid UserId { get; init; }
    public required string TagKey { get; init; }
}
