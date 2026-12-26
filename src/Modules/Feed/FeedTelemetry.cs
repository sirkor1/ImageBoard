using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Feed;

internal enum FeedOperation { Fresh }
internal enum FeedRejection { InvalidCursor, InvalidLimit }
internal enum FeedLogEvent { Rejected = 6001 }

internal static partial class FeedTelemetry
{
    internal static string TelemetryName(this FeedOperation value) => value switch
    {
        FeedOperation.Fresh => "feed.fresh",
        _ => "feed.unknown"
    };

    internal static string TelemetryName(this FeedRejection value) => value switch
    {
        FeedRejection.InvalidCursor => "invalid_cursor",
        FeedRejection.InvalidLimit => "invalid_limit",
        _ => "unknown"
    };

    [LoggerMessage(EventId = (int)FeedLogEvent.Rejected, EventName = "FreshFeedRejected",
        Level = LogLevel.Information, Message = "Запрос ленты отклонён. Причина {Reason}")]
    internal static partial void FreshFeedRejected(this ILogger logger, string reason);
}
