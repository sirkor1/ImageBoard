using System.Security.Cryptography;
using System.Text.Json;
using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Modules.ReadingHistory.Contracts;
using ImageBoard.Modules.ReadingHistory.Persistence;
using ImageBoard.Observability;
using Microsoft.AspNetCore.DataProtection;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.ReadingHistory.Features;

internal sealed class ReadingHistoryService(ReadingHistoryDbContext database, IPublicPosts posts,
    IEnumerable<IPostEngagements> sources, PendingEngagements pending, TimeProvider clock, IDataProtectionProvider protection,
    OperationObserver observer, ILogger<ReadingHistoryService> logger) : IReadingHistory, ISeenPosts
{
    private readonly IDataProtector protector = protection.CreateProtector("ImageBoard.ReadingHistory.v1");

    public async Task<bool> RecordAsync(Guid userId, Guid expectedUserId, ReadingSignal[] signals, CancellationToken token)
    {
        using var operation = observer.Start(HistoryOperation.Record.TelemetryName());
        if (userId != expectedUserId)
        {
            Reject(operation, HistoryRejection.AccountChanged);
            return false;
        }

        var visible = await posts.FilterReadableAsync(signals.Select(e => e.PostId).Distinct().ToArray(), token);
        var allowed = signals.Where(e => visible.Contains(e.PostId)).ToArray();
        if (allowed.Length > 0)
        {
            await database.MergeAsync(userId, allowed.Select(e => e.PostId).ToArray(),
                allowed.Select(e => e.ViewedAt).ToArray(), token);
        }

        operation.Success();
        TelemetryGuard.Write(logger, static log => log.Recorded());
        return true;
    }

    public async Task<IReadOnlySet<Guid>> FilterAsync(Guid userId, Guid[] candidates, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(HistoryOperation.Filter.TelemetryName());
        // Сначала проверяем владельцев. Исчезнувшая у них отметка уже зафиксирована в marks.
        var seen = await pending.FilterAsync(userId, candidates, cancellationToken);
        seen.UnionWith(await database.Marks.Where(m => m.UserId == userId && candidates.Contains(m.PostId))
            .Select(m => m.PostId).ToArrayAsync(cancellationToken));
        operation.Success();
        return seen;
    }

    public async Task<HistoryPage?> ReadAsync(Guid userId, string? cursor, CancellationToken token)
    {
        const int size = 10;
        const int batchSize = 64;
        using var operation = observer.Start(HistoryOperation.Read.TelemetryName());
        var before = cursor is null ? null : Decode(cursor);
        if (cursor is not null && before?.UserId != userId)
        {
            Reject(operation, HistoryRejection.InvalidCursor);
            return null;
        }

        await ImportAsync(userId, token);
        var cutoff = clock.GetUtcNow().AddDays(-30);
        var recent = database.Marks.AsNoTracking().Where(m => m.UserId == userId && m.ViewedAt >= cutoff);
        var items = new List<PostPreview>(size);
        HistoryCursor? last = null;
        while (true)
        {
            var query = recent;
            if (before is not null)
                query = query.Where(m => EF.Functions.LessThan(
                    ValueTuple.Create(m.ViewedAt!.Value, m.PostId), ValueTuple.Create(before.ViewedAt, before.PostId)));
            var batch = await query.OrderByDescending(m => m.ViewedAt).ThenByDescending(m => m.PostId)
                .Take(batchSize).ToArrayAsync(token);
            if (batch.Length == 0) break;

            var visible = await posts.ReadPreviewsAsync(batch.Select(m => m.PostId).ToArray(), token);
            foreach (var mark in batch)
            {
                if (!visible.TryGetValue(mark.PostId, out var post)) continue;
                if (items.Count == size)
                {
                    var next = protector.Protect(JsonSerializer.Serialize(last));
                    operation.Success();
                    return new(items, next);
                }
                items.Add(post);
                last = new(userId, mark.ViewedAt!.Value, mark.PostId);
            }

            if (batch.Length < batchSize) break;
            before = new(userId, batch[^1].ViewedAt!.Value, batch[^1].PostId);
        }

        operation.Success();
        return new(items, null);
    }

    private HistoryCursor? Decode(string cursor)
    {
        if (cursor.Length is 0 or > 1024 || cursor.Any(c => !char.IsAsciiLetterOrDigit(c) && c is not '-' and not '_'))
            return null;
        try
        {
            return JsonSerializer.Deserialize<HistoryCursor>(protector.Unprotect(cursor));
        }
        catch (CryptographicException)
        {
            return null;
        }
    }

    internal async Task ImportAsync(Guid userId, CancellationToken token)
    {
        const int limit = 128;
        using var operation = observer.Start(HistoryOperation.Import.TelemetryName());
        try
        {
            foreach (var source in sources)
            {
                while (true)
                {
                    var batch = await source.ReadAsync(userId, limit, token);
                    if (batch.Length == 0) break;
                    await database.MergeAsync(userId, batch.Select(e => e.PostId).ToArray(),
                        batch.Select(e => (DateTimeOffset?)e.ViewedAt).ToArray(), token);
                    await source.AcknowledgeAsync(userId, batch, token);
                    TelemetryGuard.Write((logger, batch.Length), static entry => entry.logger.Imported(entry.Length));
                    if (batch.Length < limit) break;
                }
            }

            operation.Success();
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested)
        {
            operation.Cancelled();
            throw;
        }
        catch
        {
            operation.Failure();
            throw;
        }
    }

    private void Reject(OperationScope operation, HistoryRejection rejection)
    {
        var reason = rejection.TelemetryName();
        operation.Rejected(reason);
        TelemetryGuard.Write((logger, reason), static entry => entry.logger.Rejected(entry.reason));
    }
}
