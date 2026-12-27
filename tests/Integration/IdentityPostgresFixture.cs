using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.EntityFrameworkCore.Diagnostics;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Npgsql;
using Testcontainers.PostgreSql;
using Xunit;

namespace ImageBoard.IntegrationTests;

public sealed class IdentityPostgresFixture : IAsyncLifetime
{
    internal const string ApiPassword = "Test database API password";
    private readonly PostgreSqlContainer postgres = new PostgreSqlBuilder("postgres:18")
        .WithDatabase("imageboard")
        .Build();
    private WebApplicationFactory<Program>? api;

    public string ConnectionString => postgres.GetConnectionString();
    public HttpClient Client { get; private set; } = null!;
    public IServiceProvider Services => api!.Services;
    internal IInterceptor[] Interceptors { get; init; } = [];
    internal TimeProvider? Clock { get; init; }
    internal TelemetryCapture Telemetry { get; } = new();

    public async Task InitializeAsync()
    {
        using var timeout = new CancellationTokenSource(TimeSpan.FromMinutes(2));
        await postgres.StartAsync(timeout.Token);
        var (exitCode, output) = await GooseTestDatabase.RunAsync(ConnectionString, ApiPassword);
        Assert.True(exitCode == 0, output);
        await ModuleDatabases.RestrictAsync(ConnectionString);
        var apiConnection = new NpgsqlConnectionStringBuilder(ConnectionString)
        {
            Username = "imageboard_api",
            Password = ApiPassword
        };
        api = new WebApplicationFactory<Program>().WithWebHostBuilder(builder =>
        {
            builder.UseEnvironment(Environments.Production);
            builder.UseSetting("ConnectionStrings:imageboard", apiConnection.ConnectionString);
            builder.ConfigureServices(services => ModuleDatabases.Configure(services, apiConnection.ConnectionString, Interceptors));
            if (Clock is not null)
                builder.ConfigureServices(services => services.AddSingleton(Clock));
            Telemetry.Configure(builder);
        });
        Client = CreateClient();
    }

    internal async Task<Guid> SessionIdAsync(Guid userId)
    {
        await using var connection = new NpgsqlConnection(ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand("SELECT id FROM identity.sessions WHERE account_id = @id", connection);
        command.Parameters.AddWithValue("id", userId);
        return Assert.IsType<Guid>(await command.ExecuteScalarAsync());
    }

    public Task PausePostgresAsync(CancellationToken cancellationToken) => postgres.PauseAsync(cancellationToken);

    public Task ResumePostgresAsync() => postgres.UnpauseAsync();

    public HttpClient CreateClient(bool handleCookies = true) => api!.CreateClient(new()
    {
        AllowAutoRedirect = false,
        BaseAddress = new Uri("https://localhost"),
        HandleCookies = handleCookies
    });

    public async Task DisposeAsync()
    {
        Client?.Dispose();
        if (api is not null)
        {
            await api.DisposeAsync();
        }

        Telemetry.Dispose();
        await postgres.DisposeAsync();
    }
}
