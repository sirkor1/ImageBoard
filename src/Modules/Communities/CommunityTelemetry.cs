using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Communities;

internal enum CommunityOperation { Exists, Create, Get, GetSummary, GetSummaries, GetMembership, Join, Leave, CanPublish, ListPublishable, ModerationScope }
internal enum CommunityEvent { MembershipPrepared }
internal enum CommunityRejection { AccountChanged, NameTaken, NotFound, NotMember, OwnerCannotLeave }
internal enum CommunityLogEvent { Created = 1001, NameTaken = 1002, Joined = 1003, Left = 1004, LeaveRejected = 1005, AccountChanged = 1006 }

internal static partial class CommunityTelemetry
{
    internal static string TelemetryName(this CommunityOperation value) => value switch
    {
        CommunityOperation.Exists => "communities.exists",
        CommunityOperation.Create => "communities.create",
        CommunityOperation.Get => "communities.get",
        CommunityOperation.GetSummary => "communities.summary",
        CommunityOperation.GetSummaries => "communities.summaries",
        CommunityOperation.ListPublishable => "communities.publishable",
        CommunityOperation.GetMembership => "communities.membership.get",
        CommunityOperation.Join => "communities.join",
        CommunityOperation.Leave => "communities.leave",
        CommunityOperation.ModerationScope => "communities.moderation_scope",
        CommunityOperation.CanPublish => "communities.can_publish",
        _ => "communities.unknown"
    };

    internal static string TelemetryName(this CommunityEvent value) => value switch
    {
        CommunityEvent.MembershipPrepared => "communities.membership_prepared",
        _ => "communities.unknown"
    };

    internal static string TelemetryName(this CommunityRejection value) => value switch
    {
        CommunityRejection.NameTaken => "name_taken",
        CommunityRejection.AccountChanged => "account_changed",
        CommunityRejection.NotFound => "not_found",
        CommunityRejection.NotMember => "not_member",
        CommunityRejection.OwnerCannotLeave => "owner_cannot_leave",
        _ => "unknown"
    };

    [LoggerMessage(EventId = (int)CommunityLogEvent.AccountChanged, EventName = "CommunityAccountChanged",
        Level = LogLevel.Information, Message = "Создание сообщества отклонено. Причина {Reason}")]
    internal static partial void CommunityAccountChanged(this ILogger logger, string reason);

    [LoggerMessage(EventId = (int)CommunityLogEvent.Created, EventName = "CommunityCreated",
        Level = LogLevel.Information, Message = "Создано сообщество {CommunityId}")]
    internal static partial void CommunityCreated(this ILogger logger, Guid communityId);

    [LoggerMessage(EventId = (int)CommunityLogEvent.NameTaken, EventName = "CommunityNameTaken",
        Level = LogLevel.Information, Message = "Создание сообщества отклонено. Причина {Reason}")]
    internal static partial void CommunityNameTaken(this ILogger logger, string reason);

    [LoggerMessage(EventId = (int)CommunityLogEvent.Joined, EventName = "CommunityJoined",
        Level = LogLevel.Information, Message = "Пользователь вступил в сообщество")]
    internal static partial void CommunityJoined(this ILogger logger);

    [LoggerMessage(EventId = (int)CommunityLogEvent.Left, EventName = "CommunityLeft",
        Level = LogLevel.Information, Message = "Пользователь вышел из сообщества")]
    internal static partial void CommunityLeft(this ILogger logger);

    [LoggerMessage(EventId = (int)CommunityLogEvent.LeaveRejected, EventName = "CommunityLeaveRejected",
        Level = LogLevel.Information, Message = "Выход из сообщества отклонён. Причина {Reason}")]
    internal static partial void CommunityLeaveRejected(this ILogger logger, string reason);
}
