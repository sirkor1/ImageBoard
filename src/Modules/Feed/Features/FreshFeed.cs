using System.Buffers.Text;
using System.Globalization;
using System.Security.Cryptography;
using System.Text.Json;
using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Observability;
using Microsoft.AspNetCore.DataProtection;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Feed.Features;

public interface IFreshFeed
{
    Task<FreshFeedPage?> ReadAsync(string? cursor, string? limit, CancellationToken cancellationToken);
}

internal sealed class FreshFeed(IPublicPosts posts, IDataProtectionProvider protection,
    OperationObserver observer, ILogger<FreshFeed> logger) : IFreshFeed
{
    private readonly IDataProtector protector = protection.CreateProtector("ImageBoard.Feed.Fresh.v1");

    public async Task<FreshFeedPage?> ReadAsync(string? cursor, string? limit, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(FeedOperation.Fresh.TelemetryName());
        var size = 10;
        // TryParse допускает нулевые символы в конце даже с NumberStyles.None.
        if (limit is not null && (limit.Contains('\0') ||
            !int.TryParse(limit, NumberStyles.None, CultureInfo.InvariantCulture, out size) || size is < 1 or > 50))
        {
            return Reject(FeedRejection.InvalidLimit);
        }

        var before = cursor is null ? null : Decode(cursor);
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

        var page = new FreshFeedPage(batch.Items.Take(size).ToArray(), nextCursor);
        operation.Success();
        return page;

        FreshFeedPage? Reject(FeedRejection rejection)
        {
            var reason = rejection.TelemetryName();
            operation.Rejected(reason);
            TelemetryGuard.Write((logger, reason), static entry => entry.logger.FreshFeedRejected(entry.reason));
            return null;
        }
    }

    private PublicationBoundary? Decode(string cursor)
    {
        if (cursor.Length == 0 || !Base64Url.IsValid(cursor) ||
            cursor.Any(c => !char.IsAsciiLetterOrDigit(c) && c is not '-' and not '_'))
        {
            return null;
        }

        try
        {
            return JsonSerializer.Deserialize<PublicationBoundary>(protector.Unprotect(cursor));
        }
        catch (CryptographicException)
        {
            return null;
        }
    }
}
