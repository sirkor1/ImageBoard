namespace ImageBoard.Modules.Feed.Features;

public interface IFreshFeed
{
    Task<FeedPage?> ReadByTagAsync(string? tag, string? cursor, string? limit, CancellationToken cancellationToken);
    Task<FeedPage?> ReadAsync(string? cursor, string? limit, CancellationToken cancellationToken);
}
