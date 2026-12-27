using System.Net;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Npgsql;
using Testcontainers.PostgreSql;
using Xunit;

namespace ImageBoard.IntegrationTests;

public sealed class PostgresReadinessTests(WebApplicationFactory<Program> factory)
    : IClassFixture<WebApplicationFactory<Program>>
{
    [Fact]
    public async Task MissingConnectionStringLeavesApiLiveButNotReady()
    {
        using var api = CreateApi(string.Empty);
        using var client = api.CreateClient(new() { AllowAutoRedirect = false });

        await AssertHealthAsync(client, "/health/ready", HttpStatusCode.ServiceUnavailable, "Unhealthy");
        await AssertHealthAsync(client, "/health/live", HttpStatusCode.OK, "Healthy");
    }

    [Fact]
    [Trait("Category", "Docker")]
    public async Task AllModuleContextsReuseTheApiDataSourceConnection()
    {
        await using var postgres = CreatePostgres();
        using var timeout = new CancellationTokenSource(TimeSpan.FromMinutes(2));
        await postgres.StartAsync(timeout.Token);
        var settings = new NpgsqlConnectionStringBuilder(postgres.GetConnectionString())
        {
            MaxPoolSize = 1,
            CommandTimeout = 17
        };
        using var api = CreateApi(settings.ConnectionString);
        var source = api.Services.GetRequiredService<NpgsqlDataSource>();
        await using var scope = api.Services.CreateAsyncScope();
        await using var connection = await source.OpenConnectionAsync(timeout.Token);
        var backend = connection.ProcessID;
        await connection.CloseAsync();

        var contexts = Directory.GetFiles(AppContext.BaseDirectory, "ImageBoard.Modules.*.dll")
            .Select(System.Reflection.Assembly.LoadFrom).SelectMany(a => a.GetTypes())
            .Where(type => !type.IsAbstract && type.IsSubclassOf(typeof(DbContext))).ToArray();
        Assert.Equal(ModuleDatabases.Schemas.Length, contexts.Length);
        foreach (var type in contexts)
        {
            var database = (DbContext)scope.ServiceProvider.GetRequiredService(type);
            await database.Database.OpenConnectionAsync(timeout.Token);
            var current = Assert.IsType<NpgsqlConnection>(database.Database.GetDbConnection());
            Assert.Equal(backend, current.ProcessID);
            Assert.Equal(17, current.CommandTimeout);
            await database.Database.CloseConnectionAsync();
        }
    }

    [Fact]
    [Trait("Category", "Docker")]
    public async Task ReachableServerWithoutRequestedDatabaseIsNotReady()
    {
        await using var postgres = CreatePostgres();
        using var timeout = new CancellationTokenSource(TimeSpan.FromMinutes(2));
        await postgres.StartAsync(timeout.Token);
        var connection = new NpgsqlConnectionStringBuilder(postgres.GetConnectionString())
        {
            Database = "missing"
        };
        using var api = CreateApi(connection.ConnectionString);
        using var client = api.CreateClient(new() { AllowAutoRedirect = false });

        await AssertHealthAsync(client, "/health/ready", HttpStatusCode.ServiceUnavailable, "Unhealthy");
        await AssertHealthAsync(client, "/health/live", HttpStatusCode.OK, "Healthy");
    }

    [Fact]
    [Trait("Category", "Docker")]
    public async Task ReadinessTracksPostgresOutageAndRecoveryWithoutRestartingApi()
    {
        await using var postgres = CreatePostgres();
        using var timeout = new CancellationTokenSource(TimeSpan.FromMinutes(2));
        await postgres.StartAsync(timeout.Token);
        using var api = CreateApi(postgres.GetConnectionString());
        using var client = api.CreateClient(new() { AllowAutoRedirect = false });
        client.Timeout = TimeSpan.FromSeconds(10);

        await AssertHealthAsync(client, "/health/ready", HttpStatusCode.OK, "Healthy");

        // Пауза сохраняет порт и открытые соединения, но база не отвечает на запросы.
        await postgres.PauseAsync(timeout.Token);
        try
        {
            await AssertHealthAsync(client, "/health/ready", HttpStatusCode.ServiceUnavailable, "Unhealthy");
            await AssertHealthAsync(client, "/health/live", HttpStatusCode.OK, "Healthy");
        }
        finally
        {
            await postgres.UnpauseAsync();
        }

        await AssertHealthAsync(client, "/health/ready", HttpStatusCode.OK, "Healthy");
    }

    private static PostgreSqlContainer CreatePostgres() =>
        new PostgreSqlBuilder("postgres:18").WithDatabase("imageboard").Build();

    private WebApplicationFactory<Program> CreateApi(string connectionString) =>
        factory.WithWebHostBuilder(builder =>
        {
            builder.UseEnvironment(Environments.Production);
            builder.UseSetting("ConnectionStrings:imageboard", connectionString);
        });

    private static async Task AssertHealthAsync(HttpClient client, string path, HttpStatusCode status, string body)
    {
        using var response = await client.GetAsync(path);

        Assert.Equal(status, response.StatusCode);
        Assert.Equal("text/plain", response.Content.Headers.ContentType?.MediaType);
        Assert.Equal(body, await response.Content.ReadAsStringAsync());
    }
}
