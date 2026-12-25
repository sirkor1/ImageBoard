using ImageBoard.Modules.Identity.Persistence;
using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;
using Npgsql;

namespace ImageBoard.Modules.Identity.Features.RegisterAccount;

public sealed class AccountRegistration
{
    private readonly IdentityDbContext database;
    private readonly IPasswordHasher<Account> passwordHasher;

    internal AccountRegistration(IdentityDbContext database, IPasswordHasher<Account> passwordHasher)
    {
        this.database = database;
        this.passwordHasher = passwordHasher;
    }

    internal async Task<AccountRegistrationResult> RegisterAsync(
        string username, string password, CancellationToken cancellationToken)
    {
        if (string.IsNullOrWhiteSpace(database.Database.GetConnectionString()))
        {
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
            return new(AccountRegistrationStatus.UsernameTaken);
        }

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
