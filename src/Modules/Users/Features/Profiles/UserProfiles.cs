using ImageBoard.Modules.Identity.Contracts;
using ImageBoard.Modules.Users.Contracts;
using ImageBoard.Modules.Users.Persistence;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Users.Features.Profiles;

public sealed class UserProfiles : IPublicProfiles
{
    private readonly UsersDbContext database;
    private readonly IAccountDirectory accounts;
    private readonly OperationObserver observer;
    private readonly ILogger<UserProfiles> logger;

    internal UserProfiles(UsersDbContext database, IAccountDirectory accounts, OperationObserver observer,
        ILogger<UserProfiles> logger)
    {
        this.database = database;
        this.accounts = accounts;
        this.observer = observer;
        this.logger = logger;
    }

    public async Task<bool> ExistsAsync(Guid id, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(ProfileOperation.Exists.TelemetryName());
        var exists = await accounts.ExistsAsync(id, cancellationToken);
        operation.Success();
        return exists;
    }

    public async Task<PublicProfile?> GetAsync(Guid userId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(ProfileOperation.Get.TelemetryName());
        if (await accounts.GetUsernameAsync(userId, cancellationToken) is not { } username)
        {
            operation.Rejected(ProfileRejection.NotFound.TelemetryName());
            return null;
        }

        var profile = await database.Profiles.AsNoTracking()
            .SingleOrDefaultAsync(row => row.UserId == userId, cancellationToken);
        operation.Success();
        return new(userId, username, profile?.DisplayName ?? username, profile?.Bio);
    }

    public async Task<IReadOnlyDictionary<Guid, string>> GetDisplayNamesAsync(
        Guid[] userIds, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(ProfileOperation.DisplayNames.TelemetryName());
        var accountsById = await accounts.GetUsernamesAsync(userIds, cancellationToken);
        var names = await database.Profiles.Where(row => userIds.Contains(row.UserId))
            .Select(row => new { row.UserId, row.DisplayName })
            .ToDictionaryAsync(row => row.UserId, row => row.DisplayName, cancellationToken);
        var result = accountsById.ToDictionary(pair => pair.Key, pair => names.GetValueOrDefault(pair.Key) ?? pair.Value);
        operation.Success();
        return result;
    }

    internal async Task<PublicProfile?> UpdateAsync(Guid userId, string? displayName, string? bio,
        CancellationToken cancellationToken)
    {
        using var operation = observer.Start(ProfileOperation.Update.TelemetryName());
        if (await accounts.GetUsernameAsync(userId, cancellationToken) is not { } username)
        {
            operation.Rejected(ProfileRejection.NotFound.TelemetryName());
            return null;
        }

        var trimmedDisplayName = displayName?.Trim() ?? string.Empty;
        var trimmedBio = bio?.Trim() ?? string.Empty;
        await database.Database.ExecuteSqlInterpolatedAsync($"""
            INSERT INTO users.profiles (user_id, display_name, bio)
            VALUES ({userId}, NULLIF({trimmedDisplayName}, ''), NULLIF({trimmedBio}, ''))
            ON CONFLICT (user_id) DO UPDATE SET display_name = EXCLUDED.display_name, bio = EXCLUDED.bio
            """, cancellationToken);

        operation.Success();
        TelemetryGuard.Write(logger, static log => log.ProfileUpdated());
        return new(userId, username, trimmedDisplayName.Length == 0 ? username : trimmedDisplayName,
            trimmedBio.Length == 0 ? null : trimmedBio);
    }
}
