using ImageBoard.Modules.Communities.Contracts;
using ImageBoard.Modules.Communities.Persistence;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Communities.Features;

internal enum LeaveResult { Left, NotFound, Owner }

public sealed class MembershipService : ICommunityPermissions
{
    private readonly CommunitiesDbContext database;
    private readonly OperationObserver observer;
    private readonly ILogger<MembershipService> logger;

    internal MembershipService(CommunitiesDbContext database, OperationObserver observer, ILogger<MembershipService> logger)
    {
        this.database = database;
        this.observer = observer;
        this.logger = logger;
    }

    public async Task<bool> CanPublishAsync(Guid communityId, Guid userId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommunityOperation.CanPublish.TelemetryName());
        var role = await ReadRoleAsync(communityId, userId, cancellationToken);
        if (!AllowsPublishing(role))
        {
            var reason = role is null ? CommunityRejection.NotFound : CommunityRejection.NotMember;
            operation.Rejected(reason.TelemetryName());
            return false;
        }

        operation.Success();
        return true;
    }

    internal async Task<MembershipResponse?> GetAsync(Guid communityId, Guid userId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommunityOperation.GetMembership.TelemetryName());
        var role = await ReadRoleAsync(communityId, userId, cancellationToken);
        if (role is null)
        {
            operation.Rejected(CommunityRejection.NotFound.TelemetryName());
            return null;
        }

        operation.Success();
        return new(role, AllowsPublishing(role));
    }

    internal async Task<bool> JoinAsync(Guid communityId, Guid userId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommunityOperation.Join.TelemetryName());
        var inserted = await database.Database.ExecuteSqlInterpolatedAsync($"""
            INSERT INTO communities.memberships (community_id, user_id, role)
            SELECT id, {userId}, 'member' FROM communities.communities WHERE id = {communityId}
            ON CONFLICT (community_id, user_id) DO NOTHING
            """, cancellationToken);
        if (inserted == 0 && !await database.Communities.AnyAsync(row => row.Id == communityId, cancellationToken))
        {
            operation.Rejected(CommunityRejection.NotFound.TelemetryName());
            return false;
        }

        operation.Success();
        if (inserted == 1)
        {
            TelemetryGuard.Write(logger, static log => log.CommunityJoined());
        }
        return true;
    }

    internal async Task<LeaveResult> LeaveAsync(Guid communityId, Guid userId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommunityOperation.Leave.TelemetryName());
        var role = await ReadRoleAsync(communityId, userId, cancellationToken);
        if (role is null)
        {
            operation.Rejected(CommunityRejection.NotFound.TelemetryName());
            return LeaveResult.NotFound;
        }

        if (role == "owner")
        {
            var reason = CommunityRejection.OwnerCannotLeave.TelemetryName();
            operation.Rejected(reason);
            TelemetryGuard.Write((logger, reason), static entry => entry.logger.CommunityLeaveRejected(entry.reason));
            return LeaveResult.Owner;
        }

        var deleted = await database.Database.ExecuteSqlInterpolatedAsync($"""
            DELETE FROM communities.removable_memberships
            WHERE community_id = {communityId} AND user_id = {userId}
            """, cancellationToken);
        operation.Success();
        if (deleted == 1)
        {
            TelemetryGuard.Write(logger, static log => log.CommunityLeft());
        }
        return LeaveResult.Left;
    }

    private static readonly string[] PublishingRoles = ["member", "owner"];

    private static bool AllowsPublishing(string? role) => PublishingRoles.Contains(role);

    internal async Task<CommunitySummary[]> ListPublishableAsync(Guid userId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommunityOperation.ListPublishable.TelemetryName());
        var communities = await (
            from membership in database.Memberships
            join community in database.Communities on membership.CommunityId equals community.Id
            where membership.UserId == userId && PublishingRoles.Contains(membership.Role)
            orderby community.NormalizedName
            select new CommunitySummary(community.Id, community.Name)
        ).ToArrayAsync(cancellationToken);
        operation.Success();
        return communities;
    }

    // null — самого сообщества нет, none — нет членства в существующем сообществе.
    private Task<string?> ReadRoleAsync(Guid communityId, Guid userId, CancellationToken cancellationToken) =>
        database.Communities.Where(community => community.Id == communityId)
            .Select(community => database.Memberships
                .Where(row => row.CommunityId == community.Id && row.UserId == userId)
                .Select(row => row.Role).FirstOrDefault() ?? "none")
            .SingleOrDefaultAsync(cancellationToken);
}
