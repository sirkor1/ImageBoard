namespace ImageBoard.Modules.Moderation.Features;

public sealed record PendingReport(Guid Id, string TargetType, Guid TargetId, Guid PostId,
    string Reason, string Status, DateTimeOffset CreatedAt, string? PendingAction);
