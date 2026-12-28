using ImageBoard.Modules.Identity.Contracts;
using ImageBoard.Modules.ReadingHistory.Contracts;
using ImageBoard.Modules.Users.Contracts;
using ImageBoard.Observability;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Feed.Features;

internal sealed partial class FeedExclusions(ICurrentUser currentUser, IIgnoredTags tags, ISeenPosts history,
    FeedMetrics metrics, ILogger<FeedExclusions> logger)
{
    internal const int ScanLimit = 4096;

    public bool Personalized => currentUser.UserId.HasValue;

    public async Task<IReadOnlySet<Guid>> SeenAsync(Guid[] ids, CancellationToken token) =>
        currentUser.UserId is { } id && ids.Length > 0
            ? await history.FilterAsync(id, ids, token)
            : new HashSet<Guid>();

    public async Task<string[]> ReadAsync(CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } id) return [];
        try
        {
            return await tags.ReadAsync(id, cancellationToken);
        }
        catch (Exception exception) when (!cancellationToken.IsCancellationRequested)
        {
            // Обход только для настройки, никогда для проверки видимости или чтения самих постов.
            var reason = IsTimeout(exception) ? "timeout" : "unavailable";
            TelemetryGuard.Write((logger, reason), static entry => Unavailable(entry.logger, entry.reason));
            metrics.RecordFallback(reason);
            return [];
        }
    }

    private static bool IsTimeout(Exception exception) =>
        exception is TimeoutException or OperationCanceledException ||
        exception.InnerException is { } inner && IsTimeout(inner);

    [LoggerMessage(EventId = 6003, EventName = "IgnoredTagsUnavailable", Level = LogLevel.Warning,
        Message = "Не удалось прочитать игнорируемые теги. Причина {Reason}")]
    private static partial void Unavailable(ILogger logger, string reason);
}
