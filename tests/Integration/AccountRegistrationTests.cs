using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using ImageBoard.Modules.Comments;
using ImageBoard.Modules.Communities;
using ImageBoard.Modules.Identity;
using ImageBoard.Modules.Posts;
using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Metadata;
using Microsoft.Extensions.DependencyInjection;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed class AccountRegistrationTests(IdentityPostgresFixture fixture) : IClassFixture<IdentityPostgresFixture>
{
    private const string Path = "/api/identity/accounts";
    private const string Password = "Sparrows over snow 27";

    [Theory]
    [InlineData(typeof(IdentityModule))]
    [InlineData(typeof(CommunitiesModule))]
    [InlineData(typeof(PostsModule))]
    [InlineData(typeof(CommentsModule))]
    public async Task GooseSchemaMatchesModuleEfModel(Type module)
    {
        using var scope = fixture.Services.CreateScope();
        var contextType = module.Assembly.GetTypes()
            .Single(type => !type.IsAbstract && type.IsSubclassOf(typeof(DbContext)));
        var database = (DbContext)scope.ServiceProvider.GetRequiredService(contextType);
        foreach (var entity in database.Model.GetEntityTypes())
        {
            await AssertTableMatchesEfModelAsync(entity);
        }
    }

    private async Task AssertTableMatchesEfModelAsync(IEntityType entity)
    {
        var table = StoreObjectIdentifier.Table(entity.GetTableName()!, entity.GetSchema());
        var expected = entity.GetProperties().Select(property => (
            Name: property.GetColumnName(table)!, Type: property.GetColumnType(),
            Nullable: property.IsNullable, Generated: property.ValueGenerated != ValueGenerated.Never));

        await using var connection = await OpenDatabaseAsync();
        await using var command = new NpgsqlCommand("""
            SELECT a.attname, pg_catalog.format_type(a.atttypid, a.atttypmod), NOT a.attnotnull,
                a.attidentity <> '' OR a.attgenerated <> '' OR a.atthasdef
            FROM pg_catalog.pg_attribute a
            JOIN pg_catalog.pg_class t ON t.oid = a.attrelid
            JOIN pg_catalog.pg_namespace s ON s.oid = t.relnamespace
            WHERE s.nspname = @schema AND t.relname = @table AND a.attnum > 0 AND NOT a.attisdropped
            """, connection);
        command.Parameters.AddWithValue("schema", table.Schema!);
        command.Parameters.AddWithValue("table", table.Name);
        var actual = new List<(string Name, string Type, bool Nullable, bool Generated)>();
        await using (var reader = await command.ExecuteReaderAsync())
        {
            while (await reader.ReadAsync())
            {
                actual.Add((reader.GetString(0), reader.GetString(1), reader.GetBoolean(2), reader.GetBoolean(3)));
            }
        }

        Assert.Equal(expected.OrderBy(column => column.Name), actual.OrderBy(column => column.Name));

        command.CommandText = """
            SELECT array_agg(a.attname::text ORDER BY k.ordinality)
            FROM pg_catalog.pg_constraint c
            JOIN pg_catalog.pg_class t ON t.oid = c.conrelid
            JOIN pg_catalog.pg_namespace s ON s.oid = t.relnamespace
            CROSS JOIN LATERAL unnest(c.conkey) WITH ORDINALITY AS k(attnum, ordinality)
            JOIN pg_catalog.pg_attribute a ON a.attrelid = t.oid AND a.attnum = k.attnum
            WHERE s.nspname = @schema AND t.relname = @table AND c.contype = 'p'
            """;
        Assert.Equal(entity.FindPrimaryKey()!.Properties.Select(property => property.GetColumnName(table)),
            Assert.IsType<string[]>(await command.ExecuteScalarAsync()));
    }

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
        var signals = fixture.Telemetry;
        signals.Clear();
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
        signals.AssertOperations("identity.register", "success", "rejected/username_taken", "rejected/username_taken");
        var registered = Assert.Single(signals.Logs, l => l.Id.Id == 3001);
        Assert.Equal("AccountRegistered", registered.Id.Name);
        var conflicts = signals.Logs.Where(l => l.Id.Id == 3002).ToArray();
        Assert.Equal(2, conflicts.Length);
        Assert.All(conflicts, log =>
        {
            Assert.Equal("UsernameTaken", log.Id.Name);
            Assert.Equal("username_taken", log.Fields["Reason"]);
        });
        signals.AssertNoLeaks(username, Password, "Test database API password", "db.query.text", "Host=", "23505:");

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
}
