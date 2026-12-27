using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Posts;

internal enum PostOperation { CanRead, Create, Get, ListAuthor, ListCommunity, Latest, FilterReadable, Candidates, Previews, ModerationScope, Hide }
public enum PostRejection { AccountChanged, PublishingDenied, InvalidTags, NotFound }
internal enum PostLogEvent { Published = 5001, PublishingDenied = 5002, Hidden = 5003 }

internal static partial class PostTelemetry
{
    internal static string TelemetryName(this PostOperation value) => value switch
    {
        PostOperation.ModerationScope => "posts.moderation_scope",
        PostOperation.Hide => "posts.hide",
        PostOperation.CanRead => "posts.can_read",
        PostOperation.FilterReadable => "posts.filter_readable",
        PostOperation.Create => "posts.create",
        PostOperation.Get => "posts.get",
        PostOperation.ListAuthor => "posts.author",
        PostOperation.ListCommunity => "posts.community",
        PostOperation.Latest => "posts.latest",
        PostOperation.Candidates => "posts.candidates",
        PostOperation.Previews => "posts.previews",
        _ => "posts.unknown"
    };

    internal static string TelemetryName(this PostRejection value) => value switch
    {
        PostRejection.PublishingDenied => "publishing_denied",
        PostRejection.AccountChanged => "account_changed",
        PostRejection.InvalidTags => "invalid_tags",
        PostRejection.NotFound => "not_found",
        _ => "unknown"
    };

    [LoggerMessage(EventId = (int)PostLogEvent.Hidden, EventName = "PostHidden",
        Level = LogLevel.Information, Message = "Пост скрыт модератором")]
    internal static partial void PostHidden(this ILogger logger);

    [LoggerMessage(EventId = (int)PostLogEvent.Published, EventName = "PostPublished",
        Level = LogLevel.Information, Message = "Пост опубликован")]
    internal static partial void PostPublished(this ILogger logger);

    [LoggerMessage(EventId = (int)PostLogEvent.PublishingDenied, EventName = "PostPublishingDenied",
        Level = LogLevel.Information, Message = "Публикация отклонена. Причина {Reason}")]
    internal static partial void PostPublishingDenied(this ILogger logger, string reason);
}
