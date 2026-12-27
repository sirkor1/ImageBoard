using ImageBoard.Modules.Communities.Contracts;
using ImageBoard.Modules.Communities.Persistence;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Logging;
using Npgsql;

namespace ImageBoard.Modules.Communities.Features;

public sealed class CommunityService : IPublicCommunities
{
    private readonly CommunitiesDbContext database;
    private readonly OperationObserver observer;
    private readonly ILogger<CommunityService> logger;

    internal CommunityService(CommunitiesDbContext database, OperationObserver observer, ILogger<CommunityService> logger)
    {
        this.database = database;
        this.observer = observer;
        this.logger = logger;
    }

    public async Task<bool> ExistsAsync(Guid id, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommunityOperation.Exists.TelemetryName());
        var exists = await database.Communities.AnyAsync(row => row.Id == id, cancellationToken);
        operation.Success();
        return exists;
    }

    internal async Task<CreateCommunityResult> CreateAsync(Guid creatorId, Guid? expectedUserId, string name, string rules, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommunityOperation.Create.TelemetryName());
        if (expectedUserId.HasValue && expectedUserId != creatorId)
        {
            var reason = CommunityRejection.AccountChanged.TelemetryName();
            operation.Rejected(reason);
            TelemetryGuard.Write((logger, reason), static entry => entry.logger.CommunityAccountChanged(entry.reason));
            return new(null, CommunityRejection.AccountChanged);
        }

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
        operation.AddEvent(CommunityEvent.MembershipPrepared.TelemetryName());

        try
        {
            await database.SaveChangesAsync(cancellationToken);
        }
        catch (DbUpdateException exception) when (exception.InnerException is PostgresException
        {
            SqlState: PostgresErrorCodes.UniqueViolation,
            ConstraintName: CommunitiesDbContext.UniqueNameIndex
        })
        {
            var reason = CommunityRejection.NameTaken.TelemetryName();
            operation.Rejected(reason);
            TelemetryGuard.Write((logger, reason), static entry => entry.logger.CommunityNameTaken(entry.reason));
            return new(null, CommunityRejection.NameTaken);
        }

        operation.Success();
        TelemetryGuard.Write((logger, id), static entry => entry.logger.CommunityCreated(entry.id));
        return new(id, null);
    }

    public async Task<IReadOnlyDictionary<Guid, CommunitySummary>> GetSummariesAsync(
        Guid[] ids, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommunityOperation.GetSummaries.TelemetryName());
        var summaries = await database.Communities.Where(row => ids.Contains(row.Id))
            .Select(row => new CommunitySummary(row.Id, row.Name))
            .ToDictionaryAsync(row => row.Id, cancellationToken);
        operation.Success();
        return summaries;
    }

    public async Task<CommunitySummary?> GetSummaryAsync(Guid id, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommunityOperation.GetSummary.TelemetryName());
        var summary = await database.Communities.Where(row => row.Id == id)
            .Select(row => new CommunitySummary(row.Id, row.Name))
            .SingleOrDefaultAsync(cancellationToken);
        if (summary is null)
        {
            operation.Rejected(CommunityRejection.NotFound.TelemetryName());
            return null;
        }

        operation.Success();
        return summary;
    }

    internal async Task<CommunityDetails?> GetAsync(Guid id, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommunityOperation.Get.TelemetryName());
        var community = await database.Communities.Where(row => row.Id == id)
            .Select(row => new CommunityDetails(row.Id, row.Name, row.Rules))
            .SingleOrDefaultAsync(cancellationToken);
        if (community is null)
        {
            operation.Rejected(CommunityRejection.NotFound.TelemetryName());
            return null;
        }

        operation.Success();
        return community;
    }
}
