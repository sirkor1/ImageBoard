using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Identity;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.Extensions.Hosting;
using Npgsql;
using Testcontainers.PostgreSql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Trait("Category", "Docker")]
public sealed class AccountRegistrationTests(AccountRegistrationTests.PostgresFixture fixture)
    : IClassFixture<AccountRegistrationTests.PostgresFixture>
{
    private const string Path = "/api/identity/accounts";
    private const string Password = "Sparrows over snow 27";

    [Fact]
    public async Task ValidRequestCreatesAccountAndReturnsOnlyPersistedId()
    {
        var username = NewUsername();
        using var response = await fixture.Client.PostAsJsonAsync(Path, new { username, password = Password });

        Assert.Equal(HttpStatusCode.Created, response.StatusCode);
        var userId = await ReadUserIdAsync(response);
        Assert.NotEqual(Guid.Empty, userId);

        await using var connection = await OpenDatabaseAsync();
        await using var command = new NpgsqlCommand("""
            SELECT id, username, password_hash FROM identity.accounts WHERE normalized_username = @username
            """, connection);
        command.Parameters.AddWithValue("username", username.ToUpperInvariant());
        await using var reader = await command.ExecuteReaderAsync();
        Assert.True(await reader.ReadAsync());
        Assert.Equal(userId, reader.GetGuid(0));
        Assert.Equal(username, reader.GetString(1));
        var hash = reader.GetString(2);
        Assert.Equal(PasswordVerificationResult.Success,
            new PasswordHasher<string>().VerifyHashedPassword(username, hash, Password));
        Assert.False(await reader.ReadAsync());
    }

    [Fact]
    public async Task ConcurrentCaseVariantsCreateExactlyOneAccount()
    {
        var username = NewUsername();
        var start = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var firstRequest = RegisterWhenReleasedAsync(username);
        var secondRequest = RegisterWhenReleasedAsync(username.ToUpperInvariant());
        start.SetResult();
        var responses = await Task.WhenAll(firstRequest, secondRequest);
        using var first = responses[0];
        using var second = responses[1];

        var created = Assert.Single(responses, response => response.StatusCode == HttpStatusCode.Created);
        var duplicate = Assert.Single(responses, response => response.StatusCode == HttpStatusCode.Conflict);
        Assert.Equal("application/problem+json", duplicate.Content.Headers.ContentType?.MediaType);
        Assert.Equal(1L, await AccountCountAsync(username));

        using var retry = await fixture.Client.PostAsJsonAsync(Path, new { username, password = Password });
        Assert.Equal(HttpStatusCode.Conflict, retry.StatusCode);
        Assert.Equal(1L, await AccountCountAsync(username));

        await using var connection = await OpenDatabaseAsync();
        await using var command = new NpgsqlCommand("""
            SELECT id FROM identity.accounts WHERE normalized_username = @username
            """, connection);
        command.Parameters.AddWithValue("username", username.ToUpperInvariant());
        Assert.Equal(await ReadUserIdAsync(created), Assert.IsType<Guid>(await command.ExecuteScalarAsync()));

        async Task<HttpResponseMessage> RegisterWhenReleasedAsync(string name)
        {
            await start.Task;
            return await fixture.Client.PostAsJsonAsync(Path, new { username = name, password = Password });
        }
    }

    [Theory]
    [InlineData(" bad_name", Password, "username")]
    [InlineData("Имя", Password, "username")]
    [InlineData(null, Password, "username")]
    [InlineData("Valid_123", "short", "password")]
    [InlineData("Valid_123", "               ", "password")]
    [InlineData("Valid_123", null, "password")]
    public async Task InvalidInputReturnsFieldErrorWithoutCreatingAccount(string? username, string? password, string field)
    {
        var before = await AccountCountAsync();
        using var response = await fixture.Client.PostAsJsonAsync(Path, new { username, password });

        Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
        Assert.Equal("application/problem+json", response.Content.Headers.ContentType?.MediaType);
        var body = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.False(string.IsNullOrWhiteSpace(body.GetProperty("errors").GetProperty(field)[0].GetString()));
        Assert.Equal(before, await AccountCountAsync());
    }

    private static string NewUsername() => $"user_{Guid.NewGuid():N}"[..24];

    private static async Task<Guid> ReadUserIdAsync(HttpResponseMessage response)
    {
        var body = await response.Content.ReadFromJsonAsync<JsonElement>();
        var property = Assert.Single(body.EnumerateObject());
        Assert.Equal("userId", property.Name);
        return property.Value.GetGuid();
    }

    private async Task<NpgsqlConnection> OpenDatabaseAsync()
    {
        var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        return connection;
    }

    private async Task<long> AccountCountAsync(string? username = null)
    {
        await using var connection = await OpenDatabaseAsync();
        await using var command = connection.CreateCommand();
        command.CommandText = "SELECT count(*) FROM identity.accounts";
        if (username is not null)
        {
            command.CommandText += " WHERE normalized_username = @username";
            command.Parameters.AddWithValue("username", username.ToUpperInvariant());
        }

        return Assert.IsType<long>(await command.ExecuteScalarAsync());
    }

    public sealed class PostgresFixture : IAsyncLifetime
    {
        private readonly PostgreSqlContainer postgres = new PostgreSqlBuilder("postgres:18")
            .WithDatabase("imageboard")
            .Build();
        private WebApplicationFactory<Program>? api;

        public string ConnectionString => postgres.GetConnectionString();
        public HttpClient Client { get; private set; } = null!;

        public async Task InitializeAsync()
        {
            using var timeout = new CancellationTokenSource(TimeSpan.FromMinutes(2));
            await postgres.StartAsync(timeout.Token);
            api = new WebApplicationFactory<Program>().WithWebHostBuilder(builder =>
            {
                builder.UseEnvironment(Environments.Production);
                builder.UseSetting("ConnectionStrings:imageboard", ConnectionString);
                builder.UseSetting("Identity:MigrateOnStartup", "true");
            });
            Client = api.CreateClient(new() { AllowAutoRedirect = false });
        }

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
}
