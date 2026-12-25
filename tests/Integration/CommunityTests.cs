using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Trait("Category", "Docker")]
public sealed class CommunityTests(IdentityPostgresFixture fixture) : IClassFixture<IdentityPostgresFixture>
{
    private const string Path = "/api/communities";

    [Fact]
    public async Task CreationAssignsSessionOwnerAndReturnsPublicLocation()
    {
        using var owner = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        var userId = await SignInAsync(owner);
        const string rules = "Уважайте собеседников.\nПредупреждайте о спойлерах.";
        using var created = await owner.PostAsJsonAsync(Path, new
        {
            name = "  Книжный клуб  ", rules = $" {rules} ", userId = Guid.NewGuid(), role = "member"
        });

        var id = await ReadIdAsync(created);
        Assert.Equal($"{Path}/{id}", created.Headers.Location?.AbsolutePath);
        using var read = await guest.GetAsync(created.Headers.Location);
        Assert.Equal(HttpStatusCode.OK, read.StatusCode);
        Assert.False(read.Headers.Contains("Set-Cookie"));
        var body = await read.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal(3, body.EnumerateObject().Count());
        Assert.Equal(id, body.GetProperty("id").GetGuid());
        Assert.Equal("Книжный клуб", body.GetProperty("name").GetString());
        Assert.Equal(rules, body.GetProperty("rules").GetString());
        await AssertOnlyOwnerAsync(id, userId);
    }

    [Fact]
    public async Task MembershipInsertFailureRollsBackCommunityAndAllowsRetry()
    {
        using var owner = fixture.CreateClient();
        var userId = await SignInAsync(owner);
        var request = new { name = "Мастерская", rules = "Публикуйте свои работы." };
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = connection.CreateCommand();
        command.CommandText = "REVOKE INSERT ON communities.memberships FROM imageboard_api";
        await command.ExecuteNonQueryAsync();
        try
        {
            using var failed = await owner.PostAsJsonAsync(Path, request);
            Assert.Equal(HttpStatusCode.InternalServerError, failed.StatusCode);
            Assert.Equal("application/problem+json", failed.Content.Headers.ContentType?.MediaType);
            command.CommandText = "SELECT count(*) FROM communities.communities WHERE name = @name";
            command.Parameters.AddWithValue("name", request.name);
            Assert.Equal(0L, await command.ExecuteScalarAsync());
        }
        finally
        {
            command.CommandText = "GRANT INSERT ON communities.memberships TO imageboard_api";
            await command.ExecuteNonQueryAsync();
        }

        using var retry = await owner.PostAsJsonAsync(Path, request);
        await AssertOnlyOwnerAsync(await ReadIdAsync(retry), userId);
    }

    [Fact]
    public async Task AnonymousOrInvalidRequestsLeaveBothTablesUnchanged()
    {
        using var client = fixture.CreateClient();
        var before = await CountsAsync();
        using var anonymous = await client.PostAsJsonAsync(Path, new { name = "Клуб", rules = "Правила" });
        Assert.Equal(HttpStatusCode.Unauthorized, anonymous.StatusCode);

        await SignInAsync(client);
        using var plainText = await client.PostAsync(Path, new StringContent("Клуб"));
        Assert.Equal(HttpStatusCode.UnsupportedMediaType, plainText.StatusCode);
        object[] invalid =
        [
            new { rules = "Правила" }, new { name = "Клуб" },
            new { name = " \t", rules = "Правила" }, new { name = "Клуб", rules = "\n " },
            new { name = "Клуб\nкино", rules = "Правила" },
            new { name = "Клуб\vкино", rules = "Правила" }, new { name = "Клуб\fкино", rules = "Правила" },
            new { name = "Кл\0уб", rules = "Правила" }, new { name = "Клуб", rules = "До\0после" },
            new { name = "Клуб", rules = "До\uFFFEпосле" },
            new { name = new string('я', 101), rules = "Правила" }, new { name = "Клуб", rules = new string('x', 4001) }
        ];
        foreach (var request in invalid)
        {
            using var response = await client.PostAsJsonAsync(Path, request);
            Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
            Assert.Equal("application/problem+json", response.Content.Headers.ContentType?.MediaType);
        }
        Assert.Equal(before, await CountsAsync());
    }

    [Fact]
    public async Task InvalidUnicodeInNameReturnsValidationErrorBeforeNormalization()
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var before = await CountsAsync();

        using var response = await client.PostAsJsonAsync(Path, new { name = "Клуб\uFFFE", rules = "Без рекламы." });

        Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
        var problem = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.True(problem.GetProperty("errors").GetProperty("Name").GetArrayLength() > 0);
        Assert.Equal(before, await CountsAsync());
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task InvisibleTextCannotReplaceRequiredContent(bool emptyName)
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var before = await CountsAsync();
        const string invisible = " \u200B\uFEFF ";
        using var response = await client.PostAsJsonAsync(Path, new
        {
            name = emptyName ? invisible : "Клуб",
            rules = emptyName ? "Правила" : invisible
        });

        Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
        Assert.Equal(before, await CountsAsync());
    }

    [Fact]
    public async Task MaximumLengthFieldsRoundTripWithoutTruncation()
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var name = "📚".PadRight(100, 'я');
        var rules = "👩‍🎨".PadRight(4000, 'x');
        using var created = await client.PostAsJsonAsync(Path, new { name, rules });
        var id = await ReadIdAsync(created);
        var body = await client.GetFromJsonAsync<JsonElement>($"{Path}/{id}");
        Assert.Equal(name, body.GetProperty("name").GetString());
        Assert.Equal(rules, body.GetProperty("rules").GetString());
    }

    [Fact]
    public async Task ConcurrentEquivalentNamesAndRetryCreateOnlyOneCommunityAndMembership()
    {
        using var client = fixture.CreateClient();
        using var otherClient = fixture.CreateClient();
        var userId = await SignInAsync(client);
        var otherUserId = await SignInAsync(otherClient);
        var before = await CountsAsync();
        var request = new { name = "Кофейня", rules = "Без рекламы." };
        var otherRequest = new { name = "  КОФЕИ\u0306НЯ ", rules = "Другие правила." };
        var responses = await Task.WhenAll(
            client.PostAsJsonAsync(Path, request),
            otherClient.PostAsJsonAsync(Path, otherRequest));
        using var first = responses[0];
        using var second = responses[1];
        var created = Assert.Single(responses, response => response.StatusCode == HttpStatusCode.Created);
        Assert.Single(responses, response => response.StatusCode == HttpStatusCode.Conflict);
        using var retry = created == first
            ? await client.PostAsJsonAsync(Path, request)
            : await otherClient.PostAsJsonAsync(Path, otherRequest);
        Assert.Equal(HttpStatusCode.Conflict, retry.StatusCode);
        Assert.Equal((before.Communities + 1, before.Memberships + 1), await CountsAsync());
        var id = await ReadIdAsync(created);
        await AssertOnlyOwnerAsync(id, created == first ? userId : otherUserId);
        var saved = await client.GetFromJsonAsync<JsonElement>($"{Path}/{id}");
        Assert.Equal(created == first ? request.rules : otherRequest.rules, saved.GetProperty("rules").GetString());
    }

    [Fact]
    public async Task UnknownAndMalformedIdsReturnNotFound()
    {
        using var guest = fixture.CreateClient();
        using var missing = await guest.GetAsync($"{Path}/{Guid.NewGuid()}");
        using var malformed = await guest.GetAsync($"{Path}/not-a-uuid");
        Assert.Equal(HttpStatusCode.NotFound, missing.StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, malformed.StatusCode);
    }

    private static async Task<Guid> SignInAsync(HttpClient client)
    {
        var credentials = new { username = $"User_{Guid.NewGuid():N}"[..24], password = "Sparrows over snow 27" };
        using var registered = await client.PostAsJsonAsync("/api/identity/accounts", credentials);
        Assert.Equal(HttpStatusCode.Created, registered.StatusCode);
        using var signedIn = await client.PostAsJsonAsync("/api/identity/session", credentials);
        Assert.Equal(HttpStatusCode.OK, signedIn.StatusCode);
        return (await registered.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("userId").GetGuid();
    }

    private static async Task<Guid> ReadIdAsync(HttpResponseMessage response)
    {
        Assert.Equal(HttpStatusCode.Created, response.StatusCode);
        var property = Assert.Single((await response.Content.ReadFromJsonAsync<JsonElement>()).EnumerateObject());
        Assert.Equal("id", property.Name);
        var id = property.Value.GetGuid();
        Assert.NotEqual(Guid.Empty, id);
        return id;
    }

    private async Task AssertOnlyOwnerAsync(Guid id, Guid userId)
    {
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand(
            "SELECT user_id, role FROM communities.memberships WHERE community_id = @id", connection);
        command.Parameters.AddWithValue("id", id);
        await using var reader = await command.ExecuteReaderAsync();
        Assert.True(await reader.ReadAsync());
        Assert.Equal(userId, reader.GetGuid(0));
        Assert.Equal("owner", reader.GetString(1));
        Assert.False(await reader.ReadAsync());
    }

    private async Task<(long Communities, long Memberships)> CountsAsync()
    {
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand("""
            SELECT (SELECT count(*) FROM communities.communities), (SELECT count(*) FROM communities.memberships)
            """, connection);
        await using var reader = await command.ExecuteReaderAsync();
        Assert.True(await reader.ReadAsync());
        return (reader.GetInt64(0), reader.GetInt64(1));
    }
}
