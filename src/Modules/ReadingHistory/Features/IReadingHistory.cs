namespace ImageBoard.Modules.ReadingHistory.Features;

public interface IReadingHistory
{
    Task<bool> RecordAsync(Guid userId, Guid expectedUserId, ReadingSignal[] signals, CancellationToken token);
    Task<HistoryPage?> ReadAsync(Guid userId, string? cursor, CancellationToken token);
}
