namespace ImageBoard.Modules.Moderation.Features;

public sealed record ReportPage(PendingReport[] Items, Guid? NextCursor, string ScopeVersion);
