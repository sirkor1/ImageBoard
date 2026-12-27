using ImageBoard.Modules.Voting.Features;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Voting;

internal enum VoteOperation { Enqueue, Summary, Batch, PostScores }
internal enum VoteLogEvent { Changed = 8001, Rejected = 8002, Completed = 8003, Failed = 8004 }

internal static partial class VoteTelemetry
{
    internal static string TelemetryName(this VoteOperation value) => value switch
    {
        VoteOperation.Enqueue => "voting.enqueue",
        VoteOperation.Batch => "voting.batch",
        VoteOperation.Summary => "voting.summary",
        VoteOperation.PostScores => "voting.post_scores",
        _ => "voting.unknown"
    };

    internal static string TelemetryName(this VoteRejection value) => value switch
    {
        VoteRejection.AccountChanged => "account_changed",
        VoteRejection.QueueFull => "queue_full",
        VoteRejection.NotFound => "not_found",
        _ => "unknown"
    };

    [LoggerMessage(EventId = (int)VoteLogEvent.Changed, EventName = "VoteChanged", Level = LogLevel.Information,
        Message = "Изменено голосов {Changed}")]
    internal static partial void VoteChanged(this ILogger logger, int changed);

    [LoggerMessage(EventId = (int)VoteLogEvent.Rejected, EventName = "VoteRejected", Level = LogLevel.Information,
        Message = "Голос отклонён. Причина {Reason}")]
    internal static partial void VoteRejected(this ILogger logger, string reason);

    [LoggerMessage(EventId = (int)VoteLogEvent.Completed, EventName = "VoteBatchCompleted", Level = LogLevel.Information,
        Message = "Пакет обработан. Получено {Received}, уникальных выборов {Unique}, недоступно {Unavailable}")]
    internal static partial void VoteBatchCompleted(this ILogger logger, int received, int unique, int unavailable);

    [LoggerMessage(EventId = (int)VoteLogEvent.Failed, EventName = "VoteBatchFailed", Level = LogLevel.Error,
        Message = "Пакет не сохранён. Получено {Received}. Ошибка {ExceptionType}. Стек {StackTrace}")]
    internal static partial void VoteBatchFailed(this ILogger logger, int received, string exceptionType, string stackTrace);
}
