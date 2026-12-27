using ImageBoard.Modules.Comments.Features;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Comments;

internal enum CommentOperation { Create, List, Get, Context, Page, Delete, Moderate, FilterActive, ActivePost }
internal enum CommentLogEvent { Created = 7001, Rejected = 7002, Deleted = 7003 }

internal static partial class CommentTelemetry
{
    internal static string TelemetryName(this CommentOperation value) => value switch
    {
        CommentOperation.Create => "comments.create",
        CommentOperation.List => "comments.list",
        CommentOperation.Context => "comments.context",
        CommentOperation.Page => "comments.page",
        CommentOperation.Delete => "comments.delete",
        CommentOperation.Moderate => "comments.moderate",
        CommentOperation.Get => "comments.get",
        CommentOperation.FilterActive => "comments.filter_active",
        CommentOperation.ActivePost => "comments.active_post",
        _ => "comments.unknown"
    };

    internal static string TelemetryName(this CommentRejection value) => value switch
    {
        CommentRejection.AccountChanged => "account_changed",
        CommentRejection.PostUnavailable => "post_unavailable",
        CommentRejection.ParentNotFound => "parent_not_found",
        CommentRejection.InvalidLimit => "invalid_limit",
        CommentRejection.InvalidCursor => "invalid_cursor",
        CommentRejection.DepthLimit => "depth_limit",
        CommentRejection.NotFound => "not_found",
        _ => "unknown"
    };

    [LoggerMessage(EventId = (int)CommentLogEvent.Created, EventName = "CommentCreated",
        Level = LogLevel.Information, Message = "Комментарий опубликован")]
    internal static partial void CommentCreated(this ILogger logger);

    [LoggerMessage(EventId = (int)CommentLogEvent.Deleted, EventName = "CommentDeleted",
        Level = LogLevel.Information, Message = "Текст комментария заменён. Причина {Reason}")]
    internal static partial void CommentDeleted(this ILogger logger, string reason);

    [LoggerMessage(EventId = (int)CommentLogEvent.Rejected, EventName = "CommentRejected",
        Level = LogLevel.Information, Message = "Комментарий отклонён. Причина {Reason}")]
    internal static partial void CommentRejected(this ILogger logger, string reason);
}
