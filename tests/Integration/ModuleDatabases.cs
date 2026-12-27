using System.Reflection;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Diagnostics;
using Microsoft.Extensions.DependencyInjection;
using Npgsql;

namespace ImageBoard.IntegrationTests;

internal static class ModuleDatabases
{
    internal static readonly string[] Schemas = ["identity", "users", "communities", "posts", "comments"];

    // Только внутри одноразового контейнера. Права на таблицы и проверки REVOKE остаются общими.
    internal static async Task RestrictAsync(string connectionString)
    {
        await using var connection = new NpgsqlConnection(connectionString);
        await connection.OpenAsync();
        foreach (var schema in Schemas)
        {
            await using var command = new NpgsqlCommand($"""
                REVOKE USAGE ON SCHEMA {schema} FROM imageboard_api;
                CREATE ROLE test_{schema} LOGIN PASSWORD '{IdentityPostgresFixture.ApiPassword}' IN ROLE imageboard_api;
                GRANT USAGE ON SCHEMA {schema} TO test_{schema};
                """, connection);
            await command.ExecuteNonQueryAsync();
        }
    }

    internal static void Configure(IServiceCollection services, string connectionString, IInterceptor[] interceptors)
    {
        var contexts = services.Select(d => d.ServiceType).Where(t => t.IsSubclassOf(typeof(DbContext)))
            .Distinct().ToArray();
        foreach (var context in contexts)
        {
            var schema = Schemas.SingleOrDefault(s => string.Equals(context.Assembly.GetName().Name,
                $"ImageBoard.Modules.{s}", StringComparison.OrdinalIgnoreCase))
                ?? throw new InvalidOperationException($"Не указан владелец {context.Name}.");
            var connection = new NpgsqlConnectionStringBuilder(connectionString) { Username = $"test_{schema}" };
            typeof(ModuleDatabases).GetMethod(nameof(ConfigureContext), BindingFlags.Static | BindingFlags.NonPublic)!
                .MakeGenericMethod(context).Invoke(null, [services, connection.ConnectionString, interceptors]);
            services.AddKeyedSingleton<Type>(schema, context);
        }
    }

    private static void ConfigureContext<T>(IServiceCollection services, string connectionString, IInterceptor[] interceptors) where T : DbContext =>
        services.ConfigureDbContext<T>(options => options.UseNpgsql(connectionString).AddInterceptors(interceptors));

    internal static DbContext Resolve(IServiceProvider services, string schema) =>
        (DbContext)services.GetRequiredService(services.GetRequiredKeyedService<Type>(schema));
}
