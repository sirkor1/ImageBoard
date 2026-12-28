namespace ImageBoard.Modules.ReadingHistory.Features;

public sealed record ReadingEventRequest(Guid PostId, string Kind, DateTimeOffset At);
