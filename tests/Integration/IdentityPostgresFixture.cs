using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.Extensions.Hosting;
using Testcontainers.PostgreSql;
using Xunit;

namespace ImageBoard.IntegrationTests;

public sealed class IdentityPostgresFixture : IAsyncLifetime
{
    private readonly PostgreSqlContainer postgres = new PostgreSqlBuilder("postgres:18")
        .WithDatabase("imageboard")
        .Build();
    private WebApplicationFactory<Program>? api;

    public string ConnectionString => postgres.GetConnectionString();
    public HttpClient Client { get; private set; } = null!;
    public IServiceProvider Services => api!.Services;

    public async Task InitializeAsync()
    {
        using var timeout = new CancellationTokenSource(TimeSpan.FromMinutes(2));
        await postgres.StartAsync(timeout.Token);
        await GooseTestDatabase.MigrateAsync(ConnectionString);
        api = new WebApplicationFactory<Program>().WithWebHostBuilder(builder =>
        {
            builder.UseEnvironment(Environments.Production);
            builder.UseSetting("ConnectionStrings:imageboard", ConnectionString);
        });
        Client = CreateClient();
    }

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

        await postgres.DisposeAsync();
    }
}
