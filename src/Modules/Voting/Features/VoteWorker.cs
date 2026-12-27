using System.Diagnostics;
using System.Threading.Channels;
using ImageBoard.Modules.Voting.Domain;
using ImageBoard.Observability;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Voting.Features;

internal sealed class VoteWorker(
    Channel<VoteInput> queue,
    IServiceScopeFactory scopes,
    ILogger<VoteWorker> logger) : BackgroundService
{
    private const int BatchSize = 50;
    private static readonly TimeSpan Window = TimeSpan.FromMilliseconds(5);

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        var reader = queue.Reader;
        var batch = new Dictionary<(string Kind, Guid Id, Guid UserId), VoteInput>(BatchSize);
        while (await reader.WaitToReadAsync(stoppingToken))
        {
            if (reader.Count < BatchSize) await Task.Delay(Window, stoppingToken);
            batch.Clear();
            var received = 0;
            while (received < BatchSize && reader.TryRead(out var vote))
            {
                batch[(vote.Kind, vote.Id, vote.UserId)] = vote;
                received++;
            }

            // Лишь итоговый выбор пары попадёт в ON CONFLICT. Пакеты сохраняются по порядку.
            await ProcessAsync(batch.Values, received, stoppingToken);
        }
    }

    private async Task ProcessAsync(IReadOnlyCollection<VoteInput> votes, int received, CancellationToken token)
    {
        await using var scope = scopes.CreateAsyncScope();
        var observer = scope.ServiceProvider.GetRequiredService<OperationObserver>();
        using var operation = observer.Start(VoteOperation.Batch.TelemetryName());
        try
        {
            var service = scope.ServiceProvider.GetRequiredService<VotingService>();
            var unavailable = await service.ApplyAsync(votes, token);
            operation.Success();
            TelemetryGuard.Write((logger, received, votes.Count, unavailable),
                static e => e.logger.VoteBatchCompleted(e.received, e.Count, e.unavailable));
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested)
        {
            operation.Cancelled();
            throw;
        }
        catch (Exception error)
        {
            operation.Failure(error);
            // Не воспроизводим старый пакет поверх новых голосов. Следующий получит чистый DbContext.
            TelemetryGuard.Write((logger, received, error), static e => e.logger.VoteBatchFailed(e.received,
                e.error.GetType().Name, new StackTrace(e.error, fNeedFileInfo: false).ToString()));
        }
    }

    public override async Task StopAsync(CancellationToken cancellationToken)
    {
        queue.Writer.TryComplete();
        try
        {
            if (ExecuteTask is { } running) await running.WaitAsync(cancellationToken);
        }
        finally
        {
            await base.StopAsync(cancellationToken);
        }
    }
}
