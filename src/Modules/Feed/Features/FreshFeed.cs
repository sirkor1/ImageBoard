using System.Text.Json;
using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Observability;
using Microsoft.AspNetCore.DataProtection;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Feed.Features;

internal sealed class FreshFeed(IPublicPosts posts, IDataProtectionProvider protection,
    OperationObserver observer, ILogger<FreshFeed> logger) : IFreshFeed
{
    private readonly IDataProtector protector = protection.CreateProtector("ImageBoard.Feed.Fresh.v1");

    public async Task<FeedPage?> ReadAsync(string? cursor, string? limit, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(FeedOperation.Fresh.TelemetryName());
        if (!FeedParameters.TrySize(limit, out var size))
        {
            return Reject(FeedRejection.InvalidLimit);
        }

        var before = cursor is null ? null : FeedParameters.Decode<PublicationBoundary>(protector, cursor);
        if (cursor is not null && before is null)
        {
            return Reject(FeedRejection.InvalidCursor);
        }

        var batch = await posts.ReadLatestAsync(size + 1, before, cancellationToken);
        string? nextCursor = null;
        if (batch.Items.Count > size)
        {
            var last = batch.Items[size - 1];
            var boundary = new PublicationBoundary(batch.Snapshot, last.PublishedAt, last.Id);
            nextCursor = protector.Protect(JsonSerializer.Serialize(boundary));
        }

        var page = new FeedPage(batch.Items.Take(size).ToArray(), nextCursor);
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
