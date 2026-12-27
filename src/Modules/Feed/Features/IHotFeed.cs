namespace ImageBoard.Modules.Feed.Features;

public interface IHotFeed
{
    Task<HotFeedResult> ReadAsync(string? cursor, string? limit, CancellationToken cancellationToken);
}
