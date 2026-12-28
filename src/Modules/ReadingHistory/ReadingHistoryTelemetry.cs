using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.ReadingHistory;

internal enum HistoryOperation { Record, Read, Filter, Import }
internal enum HistoryRejection { AccountChanged, InvalidCursor }
internal enum HistoryEvent { Recorded = 10001, Rejected = 10002, Imported = 10003 }

internal static partial class ReadingHistoryTelemetry
{
    internal static string TelemetryName(this HistoryOperation value) => value switch
    {
        HistoryOperation.Record => "reading_history.record",
        HistoryOperation.Read => "reading_history.read",
        HistoryOperation.Filter => "reading_history.filter",
        HistoryOperation.Import => "reading_history.import",
        _ => throw new ArgumentOutOfRangeException(nameof(value))
    };

    internal static string TelemetryName(this HistoryRejection value) => value switch
    {
        HistoryRejection.AccountChanged => "account_changed",
        HistoryRejection.InvalidCursor => "invalid_cursor",
        _ => throw new ArgumentOutOfRangeException(nameof(value))
    };

    [LoggerMessage((int)HistoryEvent.Recorded, LogLevel.Information, "Обработаны отметки чтения",
        EventName = "ReadingHistoryRecorded")]
    internal static partial void Recorded(this ILogger logger);

    [LoggerMessage((int)HistoryEvent.Rejected, LogLevel.Information, "История недоступна. Причина {Reason}",
        EventName = "ReadingHistoryRejected")]
    internal static partial void Rejected(this ILogger logger, string reason);

    [LoggerMessage((int)HistoryEvent.Imported, LogLevel.Information, "Перенесены отметки действий",
        EventName = "ReadingHistoryImported")]
    internal static partial void Imported(this ILogger logger);
}
