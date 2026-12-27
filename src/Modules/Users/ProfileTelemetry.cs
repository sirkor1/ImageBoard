using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Users;

internal enum ProfileOperation { Exists, Get, Update, DisplayNames }
internal enum ProfileRejection { NotFound }
internal enum ProfileLogEvent { Updated = 2001 }

internal static partial class ProfileTelemetry
{
    internal static string TelemetryName(this ProfileOperation value) => value switch
    {
        ProfileOperation.Exists => "users.profile.exists",
        ProfileOperation.Get => "users.profile.get",
        ProfileOperation.DisplayNames => "users.profile.display_names",
        ProfileOperation.Update => "users.profile.update",
        _ => "users.profile.unknown"
    };

    internal static string TelemetryName(this ProfileRejection value) => value switch
    {
        ProfileRejection.NotFound => "not_found",
        _ => "unknown"
    };

    [LoggerMessage(EventId = (int)ProfileLogEvent.Updated, EventName = "ProfileUpdated",
        Level = LogLevel.Information, Message = "Профиль обновлён")]
    internal static partial void ProfileUpdated(this ILogger logger);
}
