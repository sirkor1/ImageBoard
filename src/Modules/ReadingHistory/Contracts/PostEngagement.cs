namespace ImageBoard.Modules.ReadingHistory.Contracts;

public sealed record PostEngagement(Guid PostId, DateTimeOffset ViewedAt);
