using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.Extensions.Logging;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed class TagFeedTests : IAsyncLifetime
{
    private readonly IdentityPostgresFixture fixture = new();
    private const string Fresh = "/api/feed/fresh";
    private const string Hot = "/api/feed/hot";
    private const string Ignored = "/api/me/ignored-tags/";
    private const string Secret = "spoilersecret";
    private Guid author;
    private Guid community;
    private string Group => $"/api/posts/community/{community}";
    private HttpClient Owner => fixture.Client;

    public async Task InitializeAsync()
    {
        await fixture.InitializeAsync();
        author = await SignInAsync(Owner);
        using var created = await Owner.PostAsJsonAsync("/api/communities", new { name = "Кино", rules = "Правила" });
        community = (await created.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("id").GetGuid();
        foreach (var label in "EDCBA")
        {
            string[] tags = label is 'A' or 'C' ? ["film", Secret] : label == 'B' ? ["film"] : [];
            using var response = await Owner.PostAsJsonAsync("/api/posts", new
            {
                communityId = label == 'E' ? (Guid?)null : community, text = "PrivateMarker" + label, tags
            });
            Assert.Equal(HttpStatusCode.Created, response.StatusCode);
        }
        Assert.Equal(HttpStatusCode.NoContent, (await Owner.PutAsync(Ignored + Secret, null)).StatusCode);
        fixture.Telemetry.Clear();
    }

    public Task DisposeAsync() => fixture.DisposeAsync();

    [Theory]
    [InlineData(Fresh)]
    [InlineData(Hot)]
    public async Task FilterIsPersonalAndAppliesBeforePageBoundary(string feed)
    {
        var first = await PageAsync(Owner, feed + "?limit=2", "BD");
        fixture.Telemetry.AssertOperations("users.ignored_tags.read", "success");
        var cursor = first.GetProperty("nextCursor").GetString();
        Assert.NotEmpty(cursor!);
        var next = await PageAsync(Owner, feed + "?cursor=" + cursor, "E");
        Assert.Equal(JsonValueKind.Null, next.GetProperty("nextCursor").ValueKind);
        await PageAsync(Owner, Group, "BD");
        using var guest = fixture.CreateClient();
        using var other = fixture.CreateClient();
        await SignInAsync(other);
        await PageAsync(guest, feed, "ABCDE");
        await PageAsync(other, Group, "ABCD");
        await PageAsync(other, feed, "ABCDE");
        await PageAsync(Owner, $"/api/posts/author/{author}", "ABCDE");
        await PageAsync(Owner, "/api/posts/by-tag?tag=film", "ABC");
        var topic = await PageAsync(Owner, "/api/posts/by-tag?tag=" + Secret, "AC");
        var id = topic.GetProperty("items")[0].GetProperty("id").GetGuid();
        Assert.Equal(HttpStatusCode.OK, (await Owner.GetAsync($"/api/posts/{id}")).StatusCode);
        var before = await PageAsync(other, feed + "?limit=1", "A");
        await other.PutAsync(Ignored + Secret, null);
        await PageAsync(other, feed + "?cursor=" + before.GetProperty("nextCursor").GetString(), "BDE");

        // Заглянув за границу после B, нельзя потерять C при снятии игнора на другом устройстве.
        var single = await PageAsync(Owner, feed + "?limit=1", "B");
        await Owner.DeleteAsync(Ignored + Secret);
        await PageAsync(Owner, feed + "?cursor=" + single.GetProperty("nextCursor").GetString(), "CDE");
        await Owner.PutAsync(Ignored + Secret, null);
        await Owner.PutAsync(Ignored + "film", null);
        await Owner.DeleteAsync(Ignored + Secret);
        await PageAsync(Owner, feed, "DE");
        await Owner.DeleteAsync(Ignored + "film");
        await PageAsync(Owner, feed, "ABCDE");
        fixture.Telemetry.AssertNoLeaks(Secret, "PrivateMarker", author.ToString(), cursor!);
    }

    [Fact]
    public async Task ClientCancellationDoesNotBypassTheFilter()
    {
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var command = new NpgsqlCommand("BEGIN; LOCK TABLE users.ignored_tags IN ACCESS EXCLUSIVE MODE", db);
        await command.ExecuteNonQueryAsync();
        using var client = new CancellationTokenSource();
        var request = Owner.GetAsync(Fresh, client.Token);
        // Ждём блокировки именно на чтении настроек, иначе можно отменить проверку сессии.
        command.CommandText = """
            SELECT EXISTS (SELECT FROM pg_locks WHERE relation = 'users.ignored_tags'::regclass AND NOT granted)
            """;
        using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        while (await command.ExecuteScalarAsync(deadline.Token) is not true)
            await Task.Delay(10, deadline.Token);
        client.Cancel();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => request);
        var signals = fixture.Telemetry;
        while (!signals.Points.Any(p => Equals(p.Tags.GetValueOrDefault("operation"), "feed.fresh")
                                         && p.Name == "imageboard.operation.duration"))
            await Task.Delay(10, deadline.Token);
        signals.AssertOperations("users.ignored_tags.read", "cancelled");
        // Feed передаёт исключение выше без обработки, поэтому по соглашению исход incomplete.
        signals.AssertOperations("feed.fresh", "incomplete");
        Assert.DoesNotContain(signals.Logs, entry => entry.Id.Name == "IgnoredTagsUnavailable");
        Assert.DoesNotContain(signals.Points, point => point.Name == "imageboard.feed.ignored_tags_fallback");
    }

    [Theory]
    [InlineData("unavailable")]
    [InlineData("timeout")]
    public async Task FallbackIsMeasuredOnceAndRetriedOnContinuation(string reason)
    {
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var command = new NpgsqlCommand("""
            UPDATE posts.posts SET is_hidden = true WHERE text = 'PrivateMarkerD';
            """, db);
        await command.ExecuteNonQueryAsync();
        command.CommandText = reason == "timeout"
            ? "BEGIN; LOCK TABLE users.ignored_tags IN ACCESS EXCLUSIVE MODE"
            : "REVOKE SELECT ON users.ignored_tags FROM imageboard_api";
        await command.ExecuteNonQueryAsync();
        var signals = fixture.Telemetry;
        var page = await PageAsync(Owner, Fresh + "?limit=1", "A");
        var cursor = page.GetProperty("nextCursor").GetString();
        Assert.NotEmpty(cursor!);
        var warning = Assert.Single(signals.Logs, entry => entry.Id.Name == "IgnoredTagsUnavailable");
        Assert.Equal(LogLevel.Warning, warning.Level);
        Assert.NotEqual(default, warning.TraceId);
        Assert.Equal(reason, warning.Fields["Reason"]);
        var count = Assert.Single(signals.Points, point => point.Name == "imageboard.feed.ignored_tags_fallback");
        Assert.Equal(1, count.Value);
        Assert.Equal(reason, Assert.Single(count.Tags).Value);
        signals.AssertOperations("users.ignored_tags.read", "failed");
        signals.AssertOperations("feed.fresh", "success");
        signals.AssertNoLeaks(Secret, "PrivateMarker", author.ToString(), "permission denied", "db.query.text");
        if (reason == "unavailable") await PageAsync(Owner, Group, "ABC");
        command.CommandText = reason == "timeout" ? "ROLLBACK" : "GRANT SELECT ON users.ignored_tags TO imageboard_api";
        await command.ExecuteNonQueryAsync();
        signals.Clear();
        await PageAsync(Owner, Fresh + "?cursor=" + cursor, "BE");
        signals.AssertOperations("users.ignored_tags.read", "success");
        Assert.DoesNotContain(signals.Logs, entry => entry.Id.Name == "IgnoredTagsUnavailable");
    }

    private static async Task<JsonElement> PageAsync(HttpClient client, string path, string expected)
    {
        using var response = await client.GetAsync(path);
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.True(response.Headers.CacheControl?.NoStore);
        var page = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal(expected.Select(c => "PrivateMarker" + c),
            page.GetProperty("items").EnumerateArray().Select(p => p.GetProperty("preview").GetString()));
        return page;
    }

    private static async Task<Guid> SignInAsync(HttpClient client)
    {
        var credentials = new { username = $"User_{Guid.NewGuid():N}"[..24], password = "Sparrows over snow 27" };
        using var response = await client.PostAsJsonAsync("/api/identity/accounts", credentials);
        using var login = await client.PostAsJsonAsync("/api/identity/session", credentials);
        Assert.Equal(HttpStatusCode.OK, login.StatusCode);
        return (await response.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("userId").GetGuid();
    }
}
