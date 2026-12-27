namespace ImageBoard.Modules.Moderation.Features;

public sealed record DecisionDetails(Guid ReportId, string TargetType, Guid TargetId,
    Guid ModeratorId, string Action, DateTimeOffset DecidedAt, bool Applied);
