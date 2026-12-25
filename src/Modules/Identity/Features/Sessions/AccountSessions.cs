using ImageBoard.Modules.Identity.Persistence;
using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Identity.Features.Sessions;

public interface IAccountSessions
{
    bool IsConfigured { get; }
    Task<StartedSession?> StartAsync(string? username, string? password, CancellationToken cancellationToken);
    Task<bool> IsActiveAsync(Guid sessionId, Guid userId, CancellationToken cancellationToken);
    Task EndAsync(Guid sessionId, Guid userId, CancellationToken cancellationToken);
}

public sealed record StartedSession(Guid Id, Guid UserId, string Username, DateTimeOffset ExpiresAt);

internal sealed class AccountSessions(
    IdentityDbContext database,
    IPasswordHasher<Account> passwordHasher,
    UnknownAccount unknownAccount,
    TimeProvider clock) : IAccountSessions
{
    public bool IsConfigured => !string.IsNullOrWhiteSpace(database.Database.GetConnectionString());

    public async Task<StartedSession?> StartAsync(string? username, string? password, CancellationToken cancellationToken)
    {
        if (!AccountCredentials.IsValidUsername(username) || !AccountCredentials.IsValidPassword(password))
        {
            return null;
        }

        var normalizedUsername = username.ToUpperInvariant();
        var account = await database.Accounts.AsNoTracking().SingleOrDefaultAsync(
            account => account.NormalizedUsername == normalizedUsername, cancellationToken);
        var candidate = account ?? unknownAccount.Value;
        var verified = passwordHasher.VerifyHashedPassword(candidate, candidate.PasswordHash, password);
        if (account is null || verified == PasswordVerificationResult.Failed)
        {
            return null;
        }

        var session = new AccountSession
        {
            Id = Guid.NewGuid(),
            AccountId = account.Id,
            ExpiresAt = clock.GetUtcNow().AddHours(8)
        };
        database.Sessions.Add(session);
        await database.SaveChangesAsync(cancellationToken);
        return new StartedSession(session.Id, account.Id, account.Username, session.ExpiresAt);
    }

    public Task<bool> IsActiveAsync(Guid sessionId, Guid userId, CancellationToken cancellationToken)
    {
        var now = clock.GetUtcNow();
        return database.Sessions.AnyAsync(
            session => session.Id == sessionId && session.AccountId == userId && session.ExpiresAt > now,
            cancellationToken);
    }

    public Task EndAsync(Guid sessionId, Guid userId, CancellationToken cancellationToken) =>
        database.Sessions.Where(session => session.Id == sessionId && session.AccountId == userId)
            .ExecuteDeleteAsync(cancellationToken);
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
