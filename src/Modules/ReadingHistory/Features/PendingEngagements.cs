using System.Threading.Channels;
using ImageBoard.Modules.ReadingHistory.Contracts;

namespace ImageBoard.Modules.ReadingHistory.Features;

/// <summary>Снимок небольших очередей принадлежит одному запросу ленты.</summary>
internal sealed class PendingEngagements(IEnumerable<IPostEngagements> sources, Channel<Guid> imports)
{
    private Guid? reader;
    private readonly HashSet<Guid> pending = [];
    private readonly List<IPostEngagements> overflow = [];

    internal async Task<HashSet<Guid>> FilterAsync(Guid userId, Guid[] candidates, CancellationToken token)
    {
        if (reader != userId)
        {
            const int limit = 128;
            pending.Clear();
            overflow.Clear();
            // У владельцев отдельные контексты БД. Не перечитываем пустые очереди при доборе.
            var batches = await Task.WhenAll(sources.Select(async source =>
                (Source: source, Rows: await source.ReadAsync(userId, limit + 1, token))));
            foreach (var (source, rows) in batches)
            {
                if (rows.Length > limit) overflow.Add(source);
                else foreach (var row in rows) pending.Add(row.PostId);
            }
            reader = userId;
            // Это только сигнал для фоновой работы. При заполнении канала данные остаются у владельцев.
            if (pending.Count > 0 || overflow.Count > 0) imports.Writer.TryWrite(userId);
        }

        var matches = new HashSet<Guid>();
        if (pending.Count > 0)
            foreach (var id in candidates)
                if (pending.Contains(id)) matches.Add(id);
        foreach (var source in overflow)
            matches.UnionWith(await source.FilterAsync(userId, candidates, token));
        return matches;
    }
}
