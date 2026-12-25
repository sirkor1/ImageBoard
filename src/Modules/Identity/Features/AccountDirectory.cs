using ImageBoard.Modules.Identity.Contracts;
using ImageBoard.Modules.Identity.Persistence;
using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Identity.Features;

internal sealed class AccountDirectory(IdentityDbContext database) : IAccountDirectory
{
    public Task<string?> GetUsernameAsync(Guid userId, CancellationToken cancellationToken) =>
        database.Accounts.Where(account => account.Id == userId)
            .Select(account => account.Username)
            .SingleOrDefaultAsync(cancellationToken);
}
