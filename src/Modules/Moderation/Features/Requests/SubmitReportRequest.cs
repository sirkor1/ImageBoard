namespace ImageBoard.Modules.Moderation.Features;

public sealed record SubmitReportRequest(string TargetType, Guid TargetId, string Reason);
