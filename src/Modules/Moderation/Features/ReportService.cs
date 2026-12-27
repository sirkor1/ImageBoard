using System.Security.Cryptography;
using System.Text;
using ImageBoard.Modules.Comments.Contracts;
using ImageBoard.Modules.Communities.Contracts;
using ImageBoard.Modules.Moderation.Persistence;
using ImageBoard.Modules.Moderation.Persistence.Entities;
using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Moderation.Features;

internal sealed partial class ReportService(ModerationDbContext database, IPublicPosts posts, IPublicComments comments,
    ICommunityModeration communities, IPostModeration postModeration, ICommentModeration commentModeration,
    IConfiguration configuration, TimeProvider clock, OperationObserver observer, ILogger<ReportService> logger)
    : IReportService
{
    private readonly record struct Scope(bool Global, Guid[] Communities)
    {
        internal bool HasAccess => Global || Communities.Length > 0;

        // Сравнение страниц на клиенте, не подтверждение права. Список назначений клиенту не передаём.
        internal string Version()
        {
            var value = Global ? "global" : string.Join(",", Communities.Order());
            return Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(value)));
        }
    }

    private Scope GetScope(Guid userId)
    {
        var global = configuration.GetSection("Moderation:ModeratorIds").GetChildren()
            .Any(entry => Guid.TryParseExact(entry.Value, "D", out var id) && id != Guid.Empty && id == userId);
        return new(global, global ? [] : communities.GetModeratedCommunities(userId));
    }

    private async Task<Report?> FindReportAsync(Scope scope, Guid id, CancellationToken cancellationToken)
    {
        var report = await database.Reports.AsNoTracking().Include(row => row.Decision)
            .SingleOrDefaultAsync(row => row.Id == id, cancellationToken);
        if (report is null || scope.Global) return report;
        var allowed = await postModeration.FilterByCommunitiesAsync([report.PostId], scope.Communities, cancellationToken);
        return allowed.Contains(report.PostId) ? report : null;
    }

    public ReportResult<ReportAccess> Access(Guid userId, Guid? expectedUserId)
    {
        using var operation = observer.Start(ReportOperation.Access.TelemetryName());
        if (expectedUserId.HasValue && expectedUserId != userId)
            return Reject<ReportAccess>(operation, ReportRejection.AccountChanged);

        var access = new ReportAccess(GetScope(userId).HasAccess);
        operation.Success();
        return new(access, null);
    }

    public async Task<ReportResult<ReportReceipt>> SubmitAsync(Guid userId, Guid? expectedUserId,
        string targetType, Guid targetId, string reason, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(ReportOperation.Submit.TelemetryName());
        if (expectedUserId.HasValue && expectedUserId != userId)
            return Reject<ReportReceipt>(operation, ReportRejection.AccountChanged);
        if (targetId == Guid.Empty || targetType is not ("post" or "comment") ||
            reason is not ("spam" or "abuse" or "danger" or "other"))
            return Reject<ReportReceipt>(operation, ReportRejection.InvalidInput);

        while (true)
        {
            // Даже при повторе сначала проверяем цель. Ссылку на пост определяет владелец материала.
            Guid? postId = targetType == "comment"
                ? await comments.GetActivePostIdAsync(targetId, cancellationToken)
                : await posts.CanReadAsync(targetId, cancellationToken) ? targetId : null;
            if (!postId.HasValue) return Reject<ReportReceipt>(operation, ReportRejection.NotFound);

            var id = Guid.NewGuid();
            var createdAt = clock.GetUtcNow();
            var created = await database.Database.ExecuteSqlAsync($"""
                INSERT INTO moderation.reports (id, reporter_id, target_type, target_id, post_id, reason, status, created_at)
                VALUES ({id}, {userId}, {targetType}, {targetId}, {postId.Value}, {reason}, 'pending', {createdAt})
                ON CONFLICT (reporter_id, target_type, target_id) WHERE status = 'pending' DO NOTHING
                """, cancellationToken);
            if (created == 0)
            {
                // Модератор мог закрыть жалобу между конфликтом и чтением. Проверяем цель заново.
                id = await database.Reports.Where(row => row.ReporterId == userId && row.TargetType == targetType &&
                        row.TargetId == targetId && row.Status == "pending")
                    .Select(row => row.Id).SingleOrDefaultAsync(cancellationToken);
                if (id == Guid.Empty) continue;
                TelemetryGuard.Write(logger, static log => log.ReportRepeated());
            }
            else
            {
                TelemetryGuard.Write(logger, static log => log.ReportCreated());
            }

            operation.Success();
            return new(new(id, created == 1), null);
        }
    }

    public async Task<ReportResult<ReportPage>> QueueAsync(Guid userId, Guid? expectedUserId,
        string? cursor, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(ReportOperation.Queue.TelemetryName());
        if (expectedUserId.HasValue && expectedUserId != userId)
            return Reject<ReportPage>(operation, ReportRejection.AccountChanged);
        var scope = GetScope(userId);
        if (!scope.HasAccess) return Reject<ReportPage>(operation, ReportRejection.Forbidden);

        const int pageSize = 20;
        var batchSize = scope.Global ? pageSize + 1 : 64;
        var visible = new List<PendingReport>();
        (DateTimeOffset CreatedAt, Guid Id)? boundary = null;
        if (cursor is not null)
        {
            if (!Guid.TryParseExact(cursor, "D", out var id) ||
                await FindReportAsync(scope, id, cancellationToken) is not { } after)
                return Reject<ReportPage>(operation, ReportRejection.InvalidCursor);
            boundary = (after.CreatedAt, after.Id);
        }

        // Продвигаемся по последней прочитанной строке. Клиенту отдаём курсор только видимой жалобы.
        while (visible.Count <= pageSize)
        {
            var pending = database.Reports.Where(row => row.Status == "pending");
            if (boundary is { } last)
                pending = pending.Where(row => EF.Functions.GreaterThan(
                    ValueTuple.Create(row.CreatedAt, row.Id), ValueTuple.Create(last.CreatedAt, last.Id)));

            var batch = await pending.OrderBy(row => row.CreatedAt).ThenBy(row => row.Id).Take(batchSize)
                .Select(row => new PendingReport(row.Id, row.TargetType, row.TargetId, row.PostId, row.Reason,
                    row.Status, row.CreatedAt, row.Decision == null ? null : row.Decision.Action))
                .ToArrayAsync(cancellationToken);
            if (batch.Length == 0) break;
            if (scope.Global)
            {
                visible.AddRange(batch);
                break;
            }

            var allowed = await postModeration.FilterByCommunitiesAsync(
                batch.Select(item => item.PostId).Distinct().ToArray(), scope.Communities, cancellationToken);
            visible.AddRange(batch.Where(row => allowed.Contains(row.PostId)));
            if (batch.Length < batchSize) break;
            boundary = (batch[^1].CreatedAt, batch[^1].Id);
        }

        var page = new ReportPage(visible.Take(pageSize).ToArray(),
            visible.Count > pageSize ? visible[pageSize - 1].Id : null, scope.Version());
        operation.Success();
        return new(page, null);
    }

    private ReportResult<T> Reject<T>(OperationScope operation, ReportRejection rejection) where T : class
    {
        LogRejection(operation, rejection);
        return new(null, rejection);
    }

    private void LogRejection(OperationScope operation, ReportRejection rejection)
    {
        var reason = rejection.TelemetryName();
        operation.Rejected(reason);
        TelemetryGuard.Write((logger, reason), static entry => entry.logger.ReportRejected(entry.reason));
    }
}
