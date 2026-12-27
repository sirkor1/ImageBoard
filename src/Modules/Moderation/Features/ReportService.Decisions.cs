using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Moderation.Features;

internal sealed partial class ReportService
{
    public async Task<ReportResult<DecisionDetails>> DecisionAsync(Guid userId, Guid? expectedUserId, Guid reportId,
        CancellationToken cancellationToken)
    {
        using var operation = observer.Start(ReportOperation.Decision.TelemetryName());
        if (expectedUserId.HasValue && expectedUserId != userId)
            return Reject<DecisionDetails>(operation, ReportRejection.AccountChanged);
        var scope = GetScope(userId);
        if (!scope.HasAccess) return Reject<DecisionDetails>(operation, ReportRejection.Forbidden);
        var report = await FindReportAsync(scope, reportId, cancellationToken);
        if (report?.Decision is not { } entry) return Reject<DecisionDetails>(operation, ReportRejection.NotFound);

        operation.Success();
        return new(new(report.Id, report.TargetType, report.TargetId, entry.ModeratorId,
            entry.Action, entry.DecidedAt, report.Status == "closed"), null);
    }

    public async Task<ReportRejection?> DecideAsync(Guid userId, Guid expectedUserId, Guid reportId, string action,
        CancellationToken cancellationToken)
    {
        using var operation = observer.Start(ReportOperation.Decide.TelemetryName());
        if (userId != expectedUserId) return Rejected(ReportRejection.AccountChanged);
        var scope = GetScope(userId);
        if (!scope.HasAccess) return Rejected(ReportRejection.Forbidden);
        if (action is not ("dismiss" or "hide")) return Rejected(ReportRejection.InvalidInput);
        var report = await FindReportAsync(scope, reportId, cancellationToken);
        if (report is null) return Rejected(ReportRejection.NotFound);

        // За право принять решение конкурирует одна строка журнала. Проигравший читает победителя.
        if (report.Decision is null)
        {
            if (await RecordAsync(reportId, userId, action, cancellationToken))
            {
                TelemetryGuard.Write(logger, static log => log.DecisionRecorded());
                if (action == "dismiss") Applied();
            }
            else
            {
                report = await database.Reports.AsNoTracking().Include(row => row.Decision)
                    .SingleAsync(row => row.Id == reportId, cancellationToken);
            }
        }

        if (report.Decision is { } recorded && recorded.Action != action)
            return Rejected(ReportRejection.DecisionConflict);
        if (action == "hide" && report.Status == "pending")
        {
            // Владелец меняет только ещё видимую цель. Повтор безопасен и после потери ответа.
            if (report.TargetType == "post")
                await postModeration.HideAsync(report.TargetId, cancellationToken);
            else
                // После проверки пары postId/commentId отсутствие реплики тоже означает отсутствие текста.
                await commentModeration.DeleteByModeratorAsync(report.PostId, report.TargetId, cancellationToken);

            if (await CloseAsync(reportId, cancellationToken) != 0) Applied();
        }

        operation.Success();
        return null;

        void Applied() => TelemetryGuard.Write(logger, static log => log.DecisionApplied());
        ReportRejection Rejected(ReportRejection rejection)
        {
            LogRejection(operation, rejection);
            return rejection;
        }
    }

    private async Task<bool> RecordAsync(Guid reportId, Guid userId, string action, CancellationToken cancellationToken)
    {
        // Отклонение и закрытие выполняем в одной локальной транзакции.
        // Для скрытия фиксируем намерение до вызова другого модуля.
        await using var transaction = await database.Database.BeginTransactionAsync(cancellationToken);
        var created = await database.Database.ExecuteSqlAsync($"""
            INSERT INTO moderation.decisions (report_id, moderator_id, action, decided_at)
            VALUES ({reportId}, {userId}, {action}, {clock.GetUtcNow()})
            ON CONFLICT (report_id) DO NOTHING
            """, cancellationToken);
        if (created != 0 && action == "dismiss") await CloseAsync(reportId, cancellationToken);
        await transaction.CommitAsync(cancellationToken);
        return created != 0;
    }

    private Task<int> CloseAsync(Guid reportId, CancellationToken cancellationToken) =>
        database.Reports.Where(row => row.Id == reportId && row.Status == "pending")
            .ExecuteUpdateAsync(setters => setters.SetProperty(row => row.Status, "closed"), cancellationToken);
}
