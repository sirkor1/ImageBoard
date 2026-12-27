using ImageBoard.Modules.Comments.Contracts;
using ImageBoard.Modules.Moderation.Persistence;
using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Moderation.Features;

internal sealed class ReportService(ModerationDbContext database, IPublicPosts posts, IPublicComments comments,
    IConfiguration configuration, TimeProvider clock, OperationObserver observer, ILogger<ReportService> logger)
    : IReportService
{
    private bool IsModerator(Guid userId) => configuration.GetSection("Moderation:ModeratorIds").GetChildren()
        .Any(entry => Guid.TryParseExact(entry.Value, "D", out var id) && id != Guid.Empty && id == userId);

    public ReportResult<ReportAccess> Access(Guid userId, Guid? expectedUserId)
    {
        using var operation = observer.Start(ReportOperation.Access.TelemetryName());
        if (expectedUserId.HasValue && expectedUserId != userId)
            return Reject<ReportAccess>(operation, ReportRejection.AccountChanged);

        var access = new ReportAccess(IsModerator(userId));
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
            // Отдельная команда видит коммит конкурирующей вставки даже при ожидании на индексе.
            id = await database.Reports.Where(row => row.ReporterId == userId && row.TargetType == targetType &&
                    row.TargetId == targetId && row.Status == "pending")
                .Select(row => row.Id).SingleAsync(cancellationToken);
            TelemetryGuard.Write(logger, static log => log.ReportRepeated());
        }
        else
        {
            TelemetryGuard.Write(logger, static log => log.ReportCreated());
        }

        operation.Success();
        return new(new(id, created == 1), null);
    }

    public async Task<ReportResult<ReportPage>> QueueAsync(Guid userId, Guid? expectedUserId,
        string? cursor, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(ReportOperation.Queue.TelemetryName());
        if (expectedUserId.HasValue && expectedUserId != userId)
            return Reject<ReportPage>(operation, ReportRejection.AccountChanged);
        if (!IsModerator(userId)) return Reject<ReportPage>(operation, ReportRejection.Forbidden);

        const int pageSize = 20;
        var pending = database.Reports.Where(row => row.Status == "pending");
        if (cursor is not null)
        {
            if (!Guid.TryParseExact(cursor, "D", out var id))
                return Reject<ReportPage>(operation, ReportRejection.InvalidCursor);
            var after = await database.Reports.Where(row => row.Id == id)
                .Select(row => new { row.CreatedAt, row.Id }).SingleOrDefaultAsync(cancellationToken);
            if (after is null) return Reject<ReportPage>(operation, ReportRejection.InvalidCursor);

            pending = pending.Where(row => EF.Functions.GreaterThan(
                ValueTuple.Create(row.CreatedAt, row.Id), ValueTuple.Create(after.CreatedAt, after.Id)));
        }

        var rows = await pending.OrderBy(row => row.CreatedAt).ThenBy(row => row.Id).Take(pageSize + 1)
            .Select(row => new PendingReport(row.Id, row.TargetType, row.TargetId, row.PostId, row.Reason,
                row.Status, row.CreatedAt)).ToArrayAsync(cancellationToken);
        var page = rows.Length > pageSize
            ? new ReportPage(rows[..pageSize], rows[pageSize - 1].Id)
            : new ReportPage(rows, null);
        operation.Success();
        return new(page, null);
    }

    private ReportResult<T> Reject<T>(OperationScope operation, ReportRejection rejection) where T : class
    {
        var reason = rejection.TelemetryName();
        operation.Rejected(reason);
        TelemetryGuard.Write((logger, reason), static entry => entry.logger.ReportRejected(entry.reason));
        return new(null, rejection);
    }
}
