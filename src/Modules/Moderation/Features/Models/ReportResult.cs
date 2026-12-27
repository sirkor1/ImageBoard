namespace ImageBoard.Modules.Moderation.Features;

public sealed record ReportResult<T>(T? Value, ReportRejection? Rejection) where T : class;
