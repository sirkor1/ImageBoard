namespace ImageBoard.Modules.ReadingHistory.Features;

public sealed record ReadingSignal(Guid PostId, DateTimeOffset? ViewedAt);
