using System.Threading.Channels;
using ImageBoard.Observability;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.ReadingHistory.Features;

internal sealed class EngagementWorker(Channel<Guid> imports, IServiceScopeFactory scopes,
    ILogger<EngagementWorker> logger) : BackgroundService
{
    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        await foreach (var userId in imports.Reader.ReadAllAsync(stoppingToken))
        {
            stoppingToken.ThrowIfCancellationRequested();
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(stoppingToken);
            timeout.CancelAfter(TimeSpan.FromSeconds(2));
            try
            {
                await using var scope = scopes.CreateAsyncScope();
                await scope.ServiceProvider.GetRequiredService<ReadingHistoryService>().ImportAsync(userId, timeout.Token);
            }
            catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested)
            {
                return;
            }
            catch (Exception error)
            {
                var reason = timeout.IsCancellationRequested ? "timeout" : "failed";
                TelemetryGuard.Write((logger, reason, error), static entry =>
                    entry.logger.ImportDeferred(entry.reason, entry.error.GetType().Name));
            }
        }
    }
}
