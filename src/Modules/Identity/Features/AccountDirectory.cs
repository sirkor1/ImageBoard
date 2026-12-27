using ImageBoard.Modules.Identity.Contracts;
using ImageBoard.Modules.Identity.Persistence;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Identity.Features;

internal sealed class AccountDirectory(IdentityDbContext database, OperationObserver observer) : IAccountDirectory
{
    public async Task<bool> ExistsAsync(Guid id, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(IdentityOperation.Exists.TelemetryName());
        var exists = await database.Accounts.AnyAsync(row => row.Id == id, cancellationToken);
        operation.Success();
        return exists;
    }

    public async Task<string?> GetUsernameAsync(Guid userId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(IdentityOperation.Username.TelemetryName());
        var username = await database.Accounts.Where(account => account.Id == userId)
            .Select(account => account.Username)
            .SingleOrDefaultAsync(cancellationToken);
        if (username is null)
        {
            operation.Rejected(IdentityRejection.NotFound.TelemetryName());
            return null;
        }

        operation.Success();
        return username;
    }

    public async Task<IReadOnlyDictionary<Guid, string>> GetUsernamesAsync(
        Guid[] userIds, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(IdentityOperation.Usernames.TelemetryName());
        var names = await database.Accounts.Where(account => userIds.Contains(account.Id))
            .Select(account => new { account.Id, account.Username })
            .ToDictionaryAsync(account => account.Id, account => account.Username, cancellationToken);
        operation.Success();
        return names;
    }
}
