namespace ImageBoard.Modules.ReadingHistory.Persistence;

internal sealed record ReadingMark(Guid UserId, Guid PostId, DateTimeOffset? ViewedAt);
