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
        if (!exclusions.Personalized)
        {
            var page = await posts.ListCommunityAsync(id, before, excluded, size, cancellationToken);
            if (page is null) operation.Rejected("not_found");
            else operation.Success();
            return page;
        }

        var count = size + 1;
        var items = new List<PostPreview>(count);
        while (true)
        {
            var candidates = await posts.ReadCommunityCandidatesAsync(id, before, excluded, count, cancellationToken);
            if (candidates is null)
            {
                operation.Rejected("not_found");
                return null;
            }

            await AppendUnseenAsync(candidates, items, size + 1, cancellationToken);
            if (items.Count > size || candidates.Length < count) break;
            var last = candidates[^1];
            before = new(last.PublishedAt, last.Id);
            count = ScanSize;
        }

        operation.Success();
        return new(items.Take(size).ToArray(), items.Count > size);
    }

    public Task<FeedPage?> ReadByTagAsync(string? tag, string? cursor, string? limit, CancellationToken cancellationToken) =>
        ReadPageAsync(tag ?? "", cursor, limit, cancellationToken);

    public Task<FeedPage?> ReadAsync(string? cursor, string? limit, CancellationToken cancellationToken) =>
        ReadPageAsync(null, cursor, limit, cancellationToken);

    private const int ScanSize = 1024;

    private async Task AppendUnseenAsync(IReadOnlyList<RankingCandidate> candidates, List<PostPreview> items,
        int target, CancellationToken token)
    {
        if (candidates.Count == 0) return;
        var ids = candidates.Select(candidate => candidate.Id).ToArray();
        var seen = await exclusions.SeenAsync(ids, token);
        var remaining = ids.Where(id => !seen.Contains(id)).ToArray();
        // Запрашиваем только нужные карточки. Posts повторно проверяет доступность автора и сообщества.
        for (var start = 0; start < remaining.Length && items.Count < target;)
        {
            // Если несколько авторов недоступны, продолжаем порциями, даже когда нужна одна карточка.
            var take = start == 0 ? target - items.Count : 64;
            var end = Math.Min(remaining.Length, start + take);
            var batch = remaining[start..end];
            var visible = await posts.ReadPreviewsAsync(batch, token);
            foreach (var id in batch)
            {
                if (visible.TryGetValue(id, out var item)) items.Add(item);
                if (items.Count == target) return;
            }
            start = end;
        }
    }

    private async Task<PublicPostBatch> ReadUnseenAsync(int size, PublicationBoundary? before,
        string[] excluded, CancellationToken token)
    {
        var items = new List<PostPreview>(size + 1);
        var count = size + 1;
        while (true)
        {
            var batch = await posts.ReadCandidatesAsync(count, before, token, excluded);
            await AppendUnseenAsync(batch.Items, items, size + 1, token);
            if (items.Count > size || batch.Items.Count < count) return new(batch.Snapshot, items);

            // Граница сканирования не заменяет курсор последнего выданного поста.
            var last = batch.Items[^1];
            before = new(batch.Snapshot, last.PublishedAt, last.Id);
            count = ScanSize;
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
