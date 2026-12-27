using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Feed;

internal enum FeedOperation { Fresh, Hot, ByTag }
public enum FeedRejection { InvalidTag, InvalidCursor, InvalidLimit, SnapshotExpired }
internal enum FeedLogEvent { Rejected = 6001, HotRejected = 6002 }

internal static partial class FeedTelemetry
{
    internal static string TelemetryName(this FeedOperation value) => value switch
    {
        FeedOperation.Fresh => "feed.fresh",
        FeedOperation.ByTag => "feed.by_tag",
        FeedOperation.Hot => "feed.hot",
        _ => "feed.unknown"
    };

    internal static string TelemetryName(this FeedRejection value) => value switch
    {
        FeedRejection.InvalidTag => "invalid_tag",
        FeedRejection.InvalidCursor => "invalid_cursor",
        FeedRejection.InvalidLimit => "invalid_limit",
        FeedRejection.SnapshotExpired => "snapshot_expired",
        _ => "unknown"
    };

    [LoggerMessage(EventId = (int)FeedLogEvent.Rejected, EventName = "FreshFeedRejected",
        Level = LogLevel.Information, Message = "Запрос ленты отклонён. Причина {Reason}")]
    internal static partial void FreshFeedRejected(this ILogger logger, string reason);

    [LoggerMessage(EventId = (int)FeedLogEvent.HotRejected, EventName = "HotFeedRejected",
        Level = LogLevel.Information, Message = "Запрос «Горячего» отклонён. Причина {Reason}")]
    internal static partial void HotFeedRejected(this ILogger logger, string reason);
}
