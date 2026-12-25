using ImageBoard.Modules.Identity.Persistence;
using ImageBoard.Observability;
using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Logging;
using Npgsql;

namespace ImageBoard.Modules.Identity.Features.RegisterAccount;

public sealed class AccountRegistration
{
    private readonly IdentityDbContext database;
    private readonly IPasswordHasher<Account> passwordHasher;
    private readonly OperationObserver observer;
    private readonly ILogger<AccountRegistration> logger;

    internal AccountRegistration(IdentityDbContext database, IPasswordHasher<Account> passwordHasher,
        OperationObserver observer, ILogger<AccountRegistration> logger)
    {
        this.database = database;
        this.passwordHasher = passwordHasher;
        this.observer = observer;
        this.logger = logger;
    }

    internal async Task<AccountRegistrationResult> RegisterAsync(
        string username, string password, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(IdentityOperation.Register.TelemetryName());
        if (string.IsNullOrWhiteSpace(database.Database.GetConnectionString()))
        {
            operation.Failure();
            TelemetryGuard.Write(logger, static log => log.RegistrationUnavailable());
            return new(AccountRegistrationStatus.DatabaseUnavailable);
        }

        var account = new Account
        {
            Id = Guid.NewGuid(),
            Username = username,
            NormalizedUsername = username.ToUpperInvariant()
        };
        account.PasswordHash = passwordHasher.HashPassword(account, password);
        database.Accounts.Add(account);

        try
        {
            await database.SaveChangesAsync(cancellationToken);
        }
        catch (DbUpdateException exception) when (exception.InnerException is PostgresException
        {
            SqlState: PostgresErrorCodes.UniqueViolation,
            ConstraintName: IdentityDbContext.UniqueUsernameIndex
        })
        {
            var reason = IdentityRejection.UsernameTaken.TelemetryName();
            operation.Rejected(reason);
            TelemetryGuard.Write((logger, reason), static entry => entry.logger.UsernameTaken(entry.reason));
            return new(AccountRegistrationStatus.UsernameTaken);
        }

        operation.Success();
        TelemetryGuard.Write(logger, static log => log.AccountRegistered());
        return new(AccountRegistrationStatus.Created, account.Id);
    }
}

internal enum AccountRegistrationStatus
{
    Created,
    UsernameTaken,
    DatabaseUnavailable
}

internal readonly record struct AccountRegistrationResult(AccountRegistrationStatus Status, Guid UserId = default);
