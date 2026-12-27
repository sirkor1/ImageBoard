using System.Diagnostics.Metrics;
using ImageBoard.Observability;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Identity;

internal enum IdentityOperation { Exists, Register, SignIn, SignOut, Username, Usernames }
internal enum IdentityRejection { NotFound, UsernameTaken, InvalidCredentials, RateLimited }
internal enum IdentityLogEvent
{
    Registered = 3001,
    UsernameTaken = 3002,
    SignedIn = 3003,
    SignInRejected = 3004,
    SignedOut = 3005,
    RegistrationUnavailable = 3006
}

internal sealed class SignInMetrics(IMeterFactory meters)
{
    private readonly Histogram<double>? retryAfter = TelemetryGuard.TryCreate(() =>
        meters.Create(OperationObserver.SourceName).CreateHistogram<double>("imageboard.identity.signin.retry_after", "s"));

    internal void RecordRetryAfter(TimeSpan delay) =>
        TelemetryGuard.Write((retryAfter, delay), static m => m.retryAfter?.Record(m.delay.TotalSeconds));
}

internal static partial class IdentityTelemetry
{
    internal static string TelemetryName(this IdentityOperation value) => value switch
    {
        IdentityOperation.Exists => "identity.exists",
        IdentityOperation.Register => "identity.register",
        IdentityOperation.SignIn => "identity.signin",
        IdentityOperation.SignOut => "identity.signout",
        IdentityOperation.Username => "identity.username",
        IdentityOperation.Usernames => "identity.usernames",
        _ => "identity.unknown"
    };

    internal static string TelemetryName(this IdentityRejection value) => value switch
    {
        IdentityRejection.NotFound => "not_found",
        IdentityRejection.UsernameTaken => "username_taken",
        IdentityRejection.InvalidCredentials => "invalid_credentials",
        IdentityRejection.RateLimited => "rate_limited",
        _ => "unknown"
    };

    [LoggerMessage(EventId = (int)IdentityLogEvent.Registered, EventName = "AccountRegistered",
        Level = LogLevel.Information, Message = "Учётная запись создана")]
    internal static partial void AccountRegistered(this ILogger logger);

    [LoggerMessage(EventId = (int)IdentityLogEvent.UsernameTaken, EventName = "UsernameTaken",
        Level = LogLevel.Information, Message = "Регистрация отклонена. Причина {Reason}")]
    internal static partial void UsernameTaken(this ILogger logger, string reason);

    [LoggerMessage(EventId = (int)IdentityLogEvent.SignedIn, EventName = "SignedIn",
        Level = LogLevel.Information, Message = "Сессия создана")]
    internal static partial void SignedIn(this ILogger logger);

    [LoggerMessage(EventId = (int)IdentityLogEvent.SignInRejected, EventName = "SignInRejected",
        Level = LogLevel.Information, Message = "Вход отклонён. Причина {Reason}")]
    internal static partial void SignInRejected(this ILogger logger, string reason);

    [LoggerMessage(EventId = (int)IdentityLogEvent.SignedOut, EventName = "SignedOut",
        Level = LogLevel.Information, Message = "Сессия завершена")]
    internal static partial void SignedOut(this ILogger logger);

    [LoggerMessage(EventId = (int)IdentityLogEvent.RegistrationUnavailable, EventName = "RegistrationUnavailable",
        Level = LogLevel.Warning, Message = "Регистрация недоступна без подключения к БД")]
    internal static partial void RegistrationUnavailable(this ILogger logger);
}
