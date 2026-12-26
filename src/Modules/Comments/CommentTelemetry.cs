using ImageBoard.Modules.Comments.Features;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Comments;

internal enum CommentOperation { Create, List, Get }
internal enum CommentLogEvent { Created = 7001, Rejected = 7002 }

internal static partial class CommentTelemetry
{
    internal static string TelemetryName(this CommentOperation value) => value switch
    {
        CommentOperation.Create => "comments.create",
        CommentOperation.List => "comments.list",
        CommentOperation.Get => "comments.get",
        _ => "comments.unknown"
    };

    internal static string TelemetryName(this CommentRejection value) => value switch
    {
        CommentRejection.AccountChanged => "account_changed",
        CommentRejection.PostUnavailable => "post_unavailable",
        CommentRejection.ParentNotFound => "parent_not_found",
        CommentRejection.NotFound => "not_found",
        _ => "unknown"
    };

    [LoggerMessage(EventId = (int)CommentLogEvent.Created, EventName = "CommentCreated",
        Level = LogLevel.Information, Message = "Комментарий опубликован")]
    internal static partial void CommentCreated(this ILogger logger);

    [LoggerMessage(EventId = (int)CommentLogEvent.Rejected, EventName = "CommentRejected",
        Level = LogLevel.Information, Message = "Комментарий отклонён. Причина {Reason}")]
    internal static partial void CommentRejected(this ILogger logger, string reason);
}
