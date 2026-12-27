namespace ImageBoard.Modules.Feed.Features;

public interface IFreshFeed
{
    Task<FreshFeedPage?> ReadAsync(string? cursor, string? limit, CancellationToken cancellationToken);
}
