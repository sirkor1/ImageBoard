namespace ImageBoard.Modules.Moderation.Features;

public interface IReportService
{
    ReportResult<ReportAccess> Access(Guid userId, Guid? expectedUserId);

    Task<ReportResult<ReportReceipt>> SubmitAsync(Guid userId, Guid? expectedUserId, string targetType,
        Guid targetId, string reason, CancellationToken cancellationToken);

    Task<ReportResult<ReportPage>> QueueAsync(Guid userId, Guid? expectedUserId, string? cursor,
        CancellationToken cancellationToken);
}
