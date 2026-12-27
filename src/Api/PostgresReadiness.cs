using Microsoft.Extensions.Diagnostics.HealthChecks;
using Npgsql;

internal sealed class PostgresReadiness(NpgsqlDataSource source) : IHealthCheck
{
    internal const string Query = "SELECT 1";

    // При остановке PostgreSQL драйвер может долго подтверждать отмену. Соединение
    // остаётся у пробы до завершения очистки, а HTTP получает отказ в пределах бюджета.
    public Task<HealthCheckResult> CheckHealthAsync(
        HealthCheckContext context, CancellationToken cancellationToken = default) =>
        ProbeAsync(cancellationToken).WaitAsync(TimeSpan.FromSeconds(2), cancellationToken);

    private async Task<HealthCheckResult> ProbeAsync(CancellationToken cancellationToken)
    {
        // Таймауты проверки не должны менять настройки прикладных команд в общем пуле.
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        timeout.CancelAfter(TimeSpan.FromSeconds(1));
        await using var connection = await source.OpenConnectionAsync(timeout.Token);
        await using var command = new NpgsqlCommand(Query, connection) { CommandTimeout = 1 };
        await command.ExecuteScalarAsync(cancellationToken);
        return HealthCheckResult.Healthy();
    }
}
