using ImageBoard.Modules.Identity.Contracts;
using ImageBoard.Modules.Users.Contracts;
using ImageBoard.Modules.Users.Persistence;
using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Users.Features.Profiles;

public sealed class UserProfiles : IPublicProfiles
{
    private readonly UsersDbContext database;
    private readonly IAccountDirectory accounts;

    internal UserProfiles(UsersDbContext database, IAccountDirectory accounts)
    {
        this.database = database;
        this.accounts = accounts;
    }

    public async Task<PublicProfile?> GetAsync(Guid userId, CancellationToken cancellationToken)
    {
        if (await accounts.GetUsernameAsync(userId, cancellationToken) is not { } username)
        {
            return null;
        }

        var profile = await database.Profiles.AsNoTracking()
            .SingleOrDefaultAsync(row => row.UserId == userId, cancellationToken);
        return new(userId, username, profile?.DisplayName ?? username, profile?.Bio);
    }

    internal async Task<PublicProfile?> UpdateAsync(Guid userId, string? displayName, string? bio,
        CancellationToken cancellationToken)
    {
        if (await accounts.GetUsernameAsync(userId, cancellationToken) is not { } username)
        {
            return null;
        }

        var trimmedDisplayName = displayName?.Trim() ?? string.Empty;
        var trimmedBio = bio?.Trim() ?? string.Empty;
        await database.Database.ExecuteSqlInterpolatedAsync($"""
            INSERT INTO users.profiles (user_id, display_name, bio)
            VALUES ({userId}, NULLIF({trimmedDisplayName}, ''), NULLIF({trimmedBio}, ''))
            ON CONFLICT (user_id) DO UPDATE SET display_name = EXCLUDED.display_name, bio = EXCLUDED.bio
            """, cancellationToken);

        return new(userId, username, trimmedDisplayName.Length == 0 ? username : trimmedDisplayName,
            trimmedBio.Length == 0 ? null : trimmedBio);
    }
}
