using ImageBoard.Modules.Moderation.Features;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Moderation;

internal enum ReportOperation { Submit, Access, Queue }
internal enum ReportLogEvent { Created = 9001, Repeated = 9002, Rejected = 9003 }

internal static partial class ReportTelemetry
{
    internal static string TelemetryName(this ReportOperation value) => value switch
    {
        ReportOperation.Submit => "moderation.submit",
        ReportOperation.Queue => "moderation.queue",
        ReportOperation.Access => "moderation.access",
        _ => "moderation.unknown"
    };

    internal static string TelemetryName(this ReportRejection value) => value switch
    {
        ReportRejection.InvalidInput => "invalid_input",
        ReportRejection.AccountChanged => "account_changed",
        ReportRejection.NotFound => "not_found",
        ReportRejection.Forbidden => "forbidden",
        ReportRejection.InvalidCursor => "invalid_cursor",
        _ => "unknown"
    };

    [LoggerMessage(EventId = (int)ReportLogEvent.Created, EventName = "ReportCreated", Level = LogLevel.Information,
        Message = "Жалоба зарегистрирована")]
    internal static partial void ReportCreated(this ILogger logger);

    [LoggerMessage(EventId = (int)ReportLogEvent.Repeated, EventName = "ReportRepeated", Level = LogLevel.Information,
        Message = "Возвращён номер открытой жалобы")]
    internal static partial void ReportRepeated(this ILogger logger);

    [LoggerMessage(EventId = (int)ReportLogEvent.Rejected, EventName = "ReportRejected", Level = LogLevel.Information,
        Message = "Операция модерации отклонена. Причина {Reason}")]
    internal static partial void ReportRejected(this ILogger logger, string reason);
}
