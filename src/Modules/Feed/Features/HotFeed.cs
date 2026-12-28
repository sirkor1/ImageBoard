using System.Text.Json;
using ImageBoard.Modules.Feed.Domain;
using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Modules.Voting.Contracts;
using ImageBoard.Observability;
using Microsoft.AspNetCore.DataProtection;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Feed.Features;

internal sealed class HotFeed(IPublicPosts posts, FeedExclusions exclusions, IPostScores scores, HotSnapshots snapshots,
    IDataProtectionProvider protection, OperationObserver observer, ILogger<HotFeed> logger) : IHotFeed
{
    private readonly IDataProtector protector = protection.CreateProtector("ImageBoard.Feed.Hot.v1");

    public async Task<HotFeedResult> ReadAsync(string? cursor, string? limit, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(FeedOperation.Hot.TelemetryName());
        if (!FeedParameters.TrySize(limit, out var size))
            return Reject(FeedRejection.InvalidLimit);

        var boundary = cursor is null ? null : FeedParameters.Decode<HotCursor>(protector, cursor);
        if (cursor is not null && boundary is null)
            return Reject(FeedRejection.InvalidCursor);

        var snapshot = boundary is null
            ? await snapshots.GetOrCreateAsync(RankAsync, cancellationToken)
            : snapshots.Find(boundary.SnapshotId);
        if (snapshot is null)
            return Reject(FeedRejection.SnapshotExpired);

        var page = await ReadPageAsync(snapshot, boundary?.Position ?? 0, size, cancellationToken);
        operation.Success();
        return new(page, null);

        HotFeedResult Reject(FeedRejection rejection)
        {
            var reason = rejection.TelemetryName();
            operation.Rejected(reason);
            TelemetryGuard.Write((logger, reason), static entry => entry.logger.HotFeedRejected(entry.reason));
            return new(null, rejection);
        }
    }

    private async Task<Guid[]> RankAsync(DateTimeOffset now, CancellationToken cancellationToken)
    {
        const int batchSize = 1024;
        var ranked = new List<RankedPost>();
        PublicationBoundary? before = null;
        while (true)
        {
            var batch = await posts.ReadCandidatesAsync(batchSize, before, cancellationToken);
            if (batch.Items.Count == 0) break;

            var totals = await scores.ReadAsync(batch.Items.Select(p => p.Id).ToArray(), cancellationToken);
            foreach (var post in batch.Items)
                ranked.Add(RankedPost.Calculate(post.Id, post.PublishedAt, totals.GetValueOrDefault(post.Id), now));

            if (batch.Items.Count < batchSize) break;
            var last = batch.Items[^1];
            before = new(batch.Snapshot, last.PublishedAt, last.Id);
        }

        cancellationToken.ThrowIfCancellationRequested();
        ranked.Sort(RankedPost.CompareDescending);
        return ranked.Select(p => p.Id).ToArray();
    }

    private async Task<FeedPage> ReadPageAsync(
        HotSnapshot snapshot, int position, int size, CancellationToken cancellationToken)
    {
        var excluded = (await exclusions.ReadAsync(cancellationToken)).ToHashSet(StringComparer.Ordinal);
        var items = new List<PostPreview>(size);
        var batchSize = size + 1;
        var continuation = position;
        while (position < snapshot.PostIds.Length)
        {
            var count = Math.Min(batchSize, snapshot.PostIds.Length - position);
            var ids = snapshot.PostIds[position..(position + count)];
            var seen = await exclusions.SeenAsync(ids, cancellationToken);
            var remaining = ids.Where(id => !seen.Contains(id)).ToArray();
            if (remaining.Length == 0)
            {
                position += count;
                batchSize = 256;
                continue;
            }

            var visible = await posts.ReadPreviewsAsync(remaining, cancellationToken);
            foreach (var id in ids)
            {
                if (visible.TryGetValue(id, out var post) && !post.Tags.Any(excluded.Contains))
                {
                    if (items.Count == size)
                    {
                        // Проверка наличия следующей карточки не сдвигает курсор через игнорируемые темы.
                        // На следующей странице читатель уже мог снять игнор.
                        var next = new HotCursor(snapshot.Id, continuation);
                        return new(items, protector.Protect(JsonSerializer.Serialize(next)));
                    }

                    items.Add(post);
                    continuation = position + 1;
                }

                position++;
            }

            // При пропусках добираем крупными пакетами, в том числе для limit=1.
            batchSize = 256;
        }

        return new(items, null);
    }
}
