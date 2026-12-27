namespace ImageBoard.Modules.Feed.Features;

internal sealed record HotSnapshot(Guid Id, DateTimeOffset CreatedAt, Guid[] PostIds);
