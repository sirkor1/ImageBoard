namespace ImageBoard.Modules.Moderation.Persistence.Entities;

internal sealed class Report
{
    public Decision? Decision { get; init; }
    public Guid Id { get; init; }
    public Guid ReporterId { get; init; }
    public required string TargetType { get; init; }
    public Guid TargetId { get; init; }
    public Guid PostId { get; init; }
    public required string Reason { get; init; }
    public required string Status { get; init; }
    public DateTimeOffset CreatedAt { get; init; }
}
