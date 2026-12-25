using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Communities;

internal enum CommunityOperation { Create, Get }
internal enum CommunityEvent { MembershipPrepared }
internal enum CommunityRejection { NameTaken, NotFound }
internal enum CommunityLogEvent { Created = 1001, NameTaken = 1002 }

internal static partial class CommunityTelemetry
{
    internal static string TelemetryName(this CommunityOperation value) => value switch
    {
        CommunityOperation.Create => "communities.create",
        CommunityOperation.Get => "communities.get",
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
        CommunityRejection.NotFound => "not_found",
        _ => "unknown"
    };

    [LoggerMessage(EventId = (int)CommunityLogEvent.Created, EventName = "CommunityCreated",
        Level = LogLevel.Information, Message = "Создано сообщество {CommunityId}")]
    internal static partial void CommunityCreated(this ILogger logger, Guid communityId);

    [LoggerMessage(EventId = (int)CommunityLogEvent.NameTaken, EventName = "CommunityNameTaken",
        Level = LogLevel.Information, Message = "Создание сообщества отклонено. Причина {Reason}")]
    internal static partial void CommunityNameTaken(this ILogger logger, string reason);
}
