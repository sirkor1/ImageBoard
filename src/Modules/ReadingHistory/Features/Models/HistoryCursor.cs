namespace ImageBoard.Modules.ReadingHistory.Features;

internal sealed record HistoryCursor(Guid UserId, DateTimeOffset ViewedAt, Guid PostId);
