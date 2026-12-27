namespace ImageBoard.Modules.Posts.Features;

public sealed record PostCursor(DateTimeOffset PublishedAt, Guid Id);
