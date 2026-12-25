using ImageBoard.Modules.Identity.Persistence;
using ImageBoard.Observability;
using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Identity.Features.Sessions;

public interface IAccountSessions
{
    bool IsConfigured { get; }
    Task<StartSessionResult> StartAsync(string? username, string? password, CancellationToken cancellationToken);
    Task<bool> IsActiveAsync(Guid sessionId, Guid userId, CancellationToken cancellationToken);
    Task EndAsync(Guid sessionId, Guid userId, CancellationToken cancellationToken);
}

public sealed record StartedSession(Guid Id, Guid UserId, string Username, DateTimeOffset ExpiresAt);
public readonly record struct StartSessionResult(StartedSession? Session = null, TimeSpan? RetryAfter = null);

internal sealed class AccountSessions(
    IdentityDbContext database,
    IPasswordHasher<Account> passwordHasher,
    UnknownAccount unknownAccount,
    SignInRateLimiter signInRateLimiter,
    SignInMetrics metrics,
    OperationObserver observer,
    ILogger<AccountSessions> logger,
    TimeProvider clock) : IAccountSessions
{
    public bool IsConfigured => !string.IsNullOrWhiteSpace(database.Database.GetConnectionString());

    public async Task<StartSessionResult> StartAsync(string? username, string? password, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(IdentityOperation.SignIn.TelemetryName());
        if (!AccountCredentials.IsValidUsername(username) || !AccountCredentials.IsValidPassword(password))
        {
            return Reject(IdentityRejection.InvalidCredentials);
        }

        var normalizedUsername = username.ToUpperInvariant();
        if (signInRateLimiter.AcquireOrGetRetryAfter(normalizedUsername) is { } retryAfter)
        {
            TelemetryGuard.Write((metrics, retryAfter), static m => m.metrics.RetryAfter.Record(m.retryAfter.TotalSeconds));
            return Reject(IdentityRejection.RateLimited, retryAfter);
        }

        var account = await database.Accounts.AsNoTracking().SingleOrDefaultAsync(
            account => account.NormalizedUsername == normalizedUsername, cancellationToken);
        var candidate = account ?? unknownAccount.Value;
        var verified = passwordHasher.VerifyHashedPassword(candidate, candidate.PasswordHash, password);
        if (account is null || verified == PasswordVerificationResult.Failed)
        {
            return Reject(IdentityRejection.InvalidCredentials);
        }

        var session = new AccountSession
        {
            Id = Guid.NewGuid(),
            AccountId = account.Id,
            ExpiresAt = clock.GetUtcNow().AddHours(8)
        };
        database.Sessions.Add(session);
        await database.SaveChangesAsync(cancellationToken);
        operation.Success();
        TelemetryGuard.Write(logger, static log => log.SignedIn());
        return new StartSessionResult(new StartedSession(session.Id, account.Id, account.Username, session.ExpiresAt));

        StartSessionResult Reject(IdentityRejection rejection, TimeSpan? delay = null)
        {
            var reason = rejection.TelemetryName();
            operation.Rejected(reason);
            TelemetryGuard.Write((logger, reason), static entry => entry.logger.SignInRejected(entry.reason));
            return new StartSessionResult(RetryAfter: delay);
        }
    }

    public Task<bool> IsActiveAsync(Guid sessionId, Guid userId, CancellationToken cancellationToken)
    {
        var now = clock.GetUtcNow();
        return database.Sessions.AnyAsync(
            session => session.Id == sessionId && session.AccountId == userId && session.ExpiresAt > now,
            cancellationToken);
    }

    public async Task EndAsync(Guid sessionId, Guid userId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(IdentityOperation.SignOut.TelemetryName());
        await database.Sessions.Where(session => session.Id == sessionId && session.AccountId == userId)
            .ExecuteDeleteAsync(cancellationToken);
        operation.Success();
        TelemetryGuard.Write(logger, static log => log.SignedOut());
    }
}

internal sealed class UnknownAccount
{
    public UnknownAccount(IPasswordHasher<Account> passwordHasher)
    {
        Value = new Account { Id = Guid.Empty, Username = string.Empty, NormalizedUsername = string.Empty };
        // Сопоставимая стоимость проверки для существующего и неизвестного имени пользователя.
        Value.PasswordHash = passwordHasher.HashPassword(Value, Guid.NewGuid().ToString("N"));
    }

    public Account Value { get; }
}
