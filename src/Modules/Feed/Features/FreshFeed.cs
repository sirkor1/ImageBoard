using System.Text.Json;
using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Observability;
using Microsoft.AspNetCore.DataProtection;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Feed.Features;

internal sealed class FreshFeed(IPublicPosts posts, FeedExclusions exclusions, IDataProtectionProvider protection,
    OperationObserver observer, ILogger<FreshFeed> logger) : IFreshFeed
{
    private readonly IDataProtector protector = protection.CreateProtector("ImageBoard.Feed.Fresh.v1");

    private readonly IDataProtector tagProtector = protection.CreateProtector("ImageBoard.Feed.ByTag.v1");

    public async Task<CommunityPostsPage?> ReadCommunityAsync(Guid id, PostCursor? before, CancellationToken cancellationToken)
    {
        using var operation = observer.Start("feed.community");
        var excluded = await exclusions.ReadAsync(cancellationToken);
        var page = await posts.ListCommunityAsync(id, before, excluded, cancellationToken);
        if (page is null) operation.Rejected("not_found");
        else operation.Success();
        return page;
    }

    public Task<FeedPage?> ReadByTagAsync(string? tag, string? cursor, string? limit, CancellationToken cancellationToken) =>
        ReadPageAsync(tag ?? "", cursor, limit, cancellationToken);

    public Task<FeedPage?> ReadAsync(string? cursor, string? limit, CancellationToken cancellationToken) =>
        ReadPageAsync(null, cursor, limit, cancellationToken);

    private async Task<FeedPage?> ReadPageAsync(string? tag, string? cursor, string? limit, CancellationToken cancellationToken)
    {
        var name = tag is null ? FeedOperation.Fresh : FeedOperation.ByTag;
        using var operation = observer.Start(name.TelemetryName());
        var key = TagKey.Normalize(tag);
        if (tag is not null && key is null) return Reject(FeedRejection.InvalidTag);
        if (!FeedParameters.TrySize(limit, out var size))
        {
            return Reject(FeedRejection.InvalidLimit);
        }

        PublicationBoundary? before = null;
        if (cursor is not null)
        {
            if (key is null)
                before = FeedParameters.Decode<PublicationBoundary>(protector, cursor);
            else if (FeedParameters.Decode<TagCursor>(tagProtector, cursor) is { } topic && topic.Key == key)
                before = topic.Boundary;

            if (before is null) return Reject(FeedRejection.InvalidCursor);
        }

        var excluded = key is null ? await exclusions.ReadAsync(cancellationToken) : [];
        var batch = await posts.ReadLatestAsync(size + 1, before, cancellationToken, key, excluded);
        string? nextCursor = null;
        if (batch.Items.Count > size)
        {
            var last = batch.Items[size - 1];
            var boundary = new PublicationBoundary(batch.Snapshot, last.PublishedAt, last.Id);
            nextCursor = key is null
                ? protector.Protect(JsonSerializer.Serialize(boundary))
                : tagProtector.Protect(JsonSerializer.Serialize(new TagCursor(key, boundary)));
        }

        var page = new FeedPage(batch.Items.Take(size).ToArray(), nextCursor, key);
        operation.Success();
        return page;

        FeedPage? Reject(FeedRejection rejection)
        {
            var reason = rejection.TelemetryName();
            operation.Rejected(reason);
            TelemetryGuard.Write((logger, reason), static entry => entry.logger.FreshFeedRejected(entry.reason));
            return null;
        }
    }
}
