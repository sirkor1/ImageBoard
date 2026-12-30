using System.Text.Json;
using Npgsql;

internal static class ReleaseCapacity
{
    // Отдельный процесс docker exec. Нет HTTP-маршрута, миграций и регистрации фоновых служб.
    public static async Task<int> ReportAsync()
    {
        try
        {
            var connectionString = new NpgsqlConnectionStringBuilder(
                Environment.GetEnvironmentVariable("ConnectionStrings__imageboard"));
            var pool = connectionString.MaxPoolSize;
            connectionString.Pooling = false;
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(15));
            await using var connection = new NpgsqlConnection(connectionString.ConnectionString);
            await connection.OpenAsync(timeout.Token);
            await using var command = new NpgsqlCommand("""
                SELECT current_setting('max_connections')::integer
                     - current_setting('superuser_reserved_connections')::integer
                     - current_setting('reserved_connections')::integer
                     - count(*) FILTER (WHERE usename IS DISTINCT FROM current_user)
                FROM pg_stat_activity WHERE backend_type = 'client backend'
                """, connection);
            var slots = (long)(await command.ExecuteScalarAsync(timeout.Token))!;
            Console.WriteLine(JsonSerializer.Serialize(new { pool, slots }));
            return 0;
        }
        catch (Exception)
        {
            Console.Error.WriteLine("capacity_unavailable");
            return 1;
        }
    }
}
