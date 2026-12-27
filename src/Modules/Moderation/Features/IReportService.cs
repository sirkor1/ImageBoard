namespace ImageBoard.Modules.Moderation.Features;

public interface IReportService
{
    Task<ReportResult<DecisionDetails>> DecisionAsync(Guid userId, Guid? expectedUserId, Guid reportId,
        CancellationToken cancellationToken);

    Task<ReportRejection?> DecideAsync(Guid userId, Guid expectedUserId, Guid reportId, string action,
        CancellationToken cancellationToken);

    ReportResult<ReportAccess> Access(Guid userId, Guid? expectedUserId);

    Task<ReportResult<ReportReceipt>> SubmitAsync(Guid userId, Guid? expectedUserId, string targetType,
        Guid targetId, string reason, CancellationToken cancellationToken);

    Task<ReportResult<ReportPage>> QueueAsync(Guid userId, Guid? expectedUserId, string? cursor,
        CancellationToken cancellationToken);
}
