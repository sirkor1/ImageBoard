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
        const int size = 10;
        var batchSize = size;
        var items = new List<PostPreview>(size + 1);
        while (true)
        {
            var page = await posts.ListCommunityAsync(id, before, excluded, batchSize, cancellationToken);
            if (page is null)
            {
                operation.Rejected("not_found");
                return null;
            }
            if (!exclusions.Personalized)
            {
                operation.Success();
                return page;
            }

            var seen = await exclusions.SeenAsync(page.Items.Select(p => p.Id).ToArray(), cancellationToken);
            items.AddRange(page.Items.Where(p => !seen.Contains(p.Id)));
            if (!page.HasMore || items.Count > size) break;
            var last = page.Items[^1];
            before = new(last.PublishedAt, last.Id);
            batchSize = 128;
        }

        operation.Success();
        return new(items.Take(size).ToArray(), items.Count > size);
    }

    public Task<FeedPage?> ReadByTagAsync(string? tag, string? cursor, string? limit, CancellationToken cancellationToken) =>
        ReadPageAsync(tag ?? "", cursor, limit, cancellationToken);

    public Task<FeedPage?> ReadAsync(string? cursor, string? limit, CancellationToken cancellationToken) =>
        ReadPageAsync(null, cursor, limit, cancellationToken);

    private async Task<PublicPostBatch> ReadUnseenAsync(int size, PublicationBoundary? before,
        string[] excluded, CancellationToken token)
    {
        var items = new List<PostPreview>(size + 1);
        var count = size + 1;
        while (true)
        {
            var batch = await posts.ReadLatestAsync(count, before, token, excludedTags: excluded);
            var seen = await exclusions.SeenAsync(batch.Items.Select(p => p.Id).ToArray(), token);
            items.AddRange(batch.Items.Where(p => !seen.Contains(p.Id)).Take(size + 1 - items.Count));
            if (items.Count > size || batch.Items.Count < count) return new(batch.Snapshot, items);

            // Граница сканирования не заменяет курсор последнего выданного поста.
            var last = batch.Items[^1];
            before = new(batch.Snapshot, last.PublishedAt, last.Id);
            count = 128;
        }
    }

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
        var batch = key is null && exclusions.Personalized
            ? await ReadUnseenAsync(size, before, excluded, cancellationToken)
            : await posts.ReadLatestAsync(size + 1, before, cancellationToken, key, excluded);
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
