namespace ImageBoard.Modules.ReadingHistory.Features;

public sealed record RecordHistoryRequest(Guid ExpectedUserId, ReadingEventRequest?[] Events);
