namespace ImageBoard.Modules.Feed.Features;

internal sealed class HotSnapshots(TimeProvider clock) : IDisposable
{
    private static readonly TimeSpan Refresh = TimeSpan.FromSeconds(30);
    private static readonly TimeSpan Lifetime = TimeSpan.FromMinutes(5);
    private readonly SemaphoreSlim rebuild = new(1, 1);

    // Публикуем массив целиком. Догрузка не ждёт построения следующего снимка.
    private volatile HotSnapshot[] snapshots = [];

    internal HotSnapshot? Find(Guid id)
    {
        var now = clock.GetUtcNow();
        return snapshots.FirstOrDefault(s => s.Id == id && now - s.CreatedAt < Lifetime);
    }

    internal async Task<HotSnapshot> GetOrCreateAsync(
        Func<DateTimeOffset, CancellationToken, Task<Guid[]>> rank, CancellationToken cancellationToken)
    {
        var current = snapshots.FirstOrDefault();
        if (current is not null && clock.GetUtcNow() - current.CreatedAt < Refresh)
            return current;

        await rebuild.WaitAsync(cancellationToken);
        try
        {
            var now = clock.GetUtcNow();
            current = snapshots.FirstOrDefault();
            if (current is not null && now - current.CreatedAt < Refresh)
                return current;

            var ids = await rank(now, cancellationToken);
            cancellationToken.ThrowIfCancellationRequested();
            var created = clock.GetUtcNow();
            var snapshot = new HotSnapshot(Guid.NewGuid(), created, ids);
            snapshots = [snapshot, .. snapshots.Where(s => created - s.CreatedAt < Lifetime)];
            return snapshot;
        }
        finally
        {
            rebuild.Release();
        }
    }

    public void Dispose() => rebuild.Dispose();
}
