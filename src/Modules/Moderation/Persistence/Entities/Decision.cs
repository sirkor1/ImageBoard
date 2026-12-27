namespace ImageBoard.Modules.Moderation.Persistence.Entities;

internal sealed class Decision
{
    public Guid ReportId { get; init; }
    public Guid ModeratorId { get; init; }
    public required string Action { get; init; }
    public DateTimeOffset DecidedAt { get; init; }
}
