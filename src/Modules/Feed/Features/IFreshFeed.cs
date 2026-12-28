using ImageBoard.Modules.Posts.Contracts;

namespace ImageBoard.Modules.Feed.Features;

public interface IFreshFeed
{
    PostCursor? DecodeCommunityCursor(Guid id, string cursor);
    Task<CommunityPostsPage?> ReadCommunityAsync(Guid id, PostCursor? before, CancellationToken cancellationToken);
    Task<FeedPage?> ReadByTagAsync(string? tag, string? cursor, string? limit, CancellationToken cancellationToken);
    Task<FeedPage?> ReadAsync(string? cursor, string? limit, CancellationToken cancellationToken);
}
