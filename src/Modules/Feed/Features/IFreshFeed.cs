namespace ImageBoard.Modules.Feed.Features;

public interface IFreshFeed
{
    Task<FeedPage?> ReadAsync(string? cursor, string? limit, CancellationToken cancellationToken);
}
