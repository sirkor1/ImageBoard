using ImageBoard.Modules.Communities.Persistence;
using Microsoft.EntityFrameworkCore;
using Npgsql;

namespace ImageBoard.Modules.Communities.Features;

public sealed class CommunityService
{
    private readonly CommunitiesDbContext database;

    internal CommunityService(CommunitiesDbContext database) => this.database = database;

    internal async Task<Guid?> CreateAsync(Guid creatorId, string name, string rules, CancellationToken cancellationToken)
    {
        var id = Guid.NewGuid();
        var trimmedName = name.Trim();
        database.Communities.Add(new Community
        {
            Id = id,
            Name = trimmedName,
            NormalizedName = trimmedName.Normalize().ToUpperInvariant(),
            Rules = rules.Trim()
        });
        database.Memberships.Add(new Membership { CommunityId = id, UserId = creatorId, Role = "owner" });

        try
        {
            await database.SaveChangesAsync(cancellationToken);
            return id;
        }
        catch (DbUpdateException exception) when (exception.InnerException is PostgresException
        {
            SqlState: PostgresErrorCodes.UniqueViolation,
            ConstraintName: CommunitiesDbContext.UniqueNameIndex
        })
        {
            return null;
        }
    }

    internal Task<CommunityResponse?> GetAsync(Guid id, CancellationToken cancellationToken) =>
        database.Communities.Where(row => row.Id == id)
            .Select(row => new CommunityResponse(row.Id, row.Name, row.Rules))
            .SingleOrDefaultAsync(cancellationToken);
}
