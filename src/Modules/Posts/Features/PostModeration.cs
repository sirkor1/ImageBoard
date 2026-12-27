using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Modules.Posts.Persistence;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Posts.Features;

internal sealed class PostModeration(PostsDbContext database, OperationObserver observer, ILogger<PostModeration> logger)
    : IPostModeration
{
    public async Task<IReadOnlySet<Guid>> FilterByCommunitiesAsync(Guid[] postIds, Guid[] communityIds,
        CancellationToken cancellationToken)
    {
        using var operation = observer.Start(PostOperation.ModerationScope.TelemetryName());
        var ids = await database.Posts
            .Where(post => postIds.Contains(post.Id) && post.CommunityId.HasValue && communityIds.Contains(post.CommunityId.Value))
            .Select(post => post.Id).ToArrayAsync(cancellationToken);
        operation.Success();
        return ids.ToHashSet();
    }

    public async Task HideAsync(Guid postId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(PostOperation.Hide.TelemetryName());
        var changed = await database.Posts.Where(post => post.Id == postId && !post.IsHidden)
            .ExecuteUpdateAsync(setters => setters.SetProperty(post => post.IsHidden, true), cancellationToken);
        operation.Success();
        if (changed != 0) TelemetryGuard.Write(logger, static log => log.PostHidden());
    }
}
