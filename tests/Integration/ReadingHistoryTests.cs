using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed class ReadingHistoryTests : IAsyncLifetime
{
    private const string History = "/api/reading-history";
    private const string Fresh = "/api/feed/fresh";
    private const string Hot = "/api/feed/hot";
    private readonly IdentityPostgresFixture fixture = new();
    private readonly object credentials = new { username = "HistoryReader", password = "Synthetic reader 27" };
    private readonly Dictionary<char, Guid> ids = [];
    private HttpClient Reader => fixture.Client;
    private Guid user;
    private Guid community;

    public async Task InitializeAsync()
    {
        await fixture.InitializeAsync();
        user = (await CreateAsync("/api/identity/accounts", credentials)).GetProperty("userId").GetGuid();
        (await Reader.PostAsJsonAsync("/api/identity/session", credentials)).EnsureSuccessStatusCode();
        community = (await CreateAsync("/api/communities", new { name = "Чтение", rules = "Правила" }))
            .GetProperty("id").GetGuid();
        foreach (var label in "EDCBA")
            ids[label] = (await CreateAsync("/api/posts", new
            {
                text = "HistoryMarker" + label, communityId = label == 'E' ? (Guid?)null : community,
                tags = new[] { "historytag" }
            })).GetProperty("id").GetGuid();
        fixture.Telemetry.Clear();
    }

    public Task DisposeAsync() => fixture.DisposeAsync();

    [Fact]
    public async Task OnlyTheSessionOwnerCanWriteVisiblePostsAndReadHistory()
    {
        using var guest = fixture.CreateClient();
        Assert.Equal(HttpStatusCode.Unauthorized, (await guest.GetAsync(History)).StatusCode);
        Assert.Equal(HttpStatusCode.Unauthorized, (await guest.PostAsJsonAsync(History, new { })).StatusCode);
        var now = DateTimeOffset.UtcNow;
        Assert.Equal(HttpStatusCode.Conflict, (await Reader.PostAsJsonAsync(History,
            new { expectedUserId = Guid.NewGuid(), events = new[] { Event('B', now) } })).StatusCode);
        fixture.Telemetry.AssertOperations("reading_history.record", "rejected/account_changed");
        Assert.Equal(HttpStatusCode.BadRequest, (await Reader.PostAsJsonAsync(History,
            new { expectedUserId = user, events = new[] { Event('B', now, "engaged") } })).StatusCode);
        Assert.Equal(HttpStatusCode.BadRequest, (await Reader.GetAsync(History + "?cursor=broken")).StatusCode);
        await PageAsync(Reader, Fresh, "ABCDE");
        await PageAsync(Reader, History, "");
        fixture.Telemetry.Clear();
        await RecordAsync(Event('B', now), Event('B', now), Event('A', now, "seen"));
        fixture.Telemetry.AssertOperations("reading_history.record", "success");
        await PageAsync(Reader, History, "B");
        await SqlAsync("UPDATE posts.posts SET is_hidden = true WHERE text = 'HistoryMarkerB'");
        await PageAsync(Reader, History, "");
        fixture.Telemetry.AssertNoLeaks("HistoryMarker", ids['B'].ToString(), user.ToString(), "db.query.text");
    }

    [Theory]
    [InlineData(Fresh)]
    [InlineData(Hot)]
    public async Task ReorderedSignalsFilterAcrossDevicesAndPreserveCursor(string path)
    {
        var now = DateTimeOffset.UtcNow.AddSeconds(-1);
        using var device = fixture.CreateClient();
        (await device.PostAsJsonAsync("/api/identity/session", credentials)).EnsureSuccessStatusCode();
        var cursor = await PageAsync(device, path + "?limit=1", "A");
        await Task.WhenAll(
            RecordAsync(Event('A', now, "seen"), Event('C', now), Event('E', now.AddDays(-31))),
            RecordAsync(Event('C', now.AddMinutes(-3)), Event('A', now.AddMinutes(-1))),
            RecordAsync(Event('C', now.AddMinutes(-2), "seen")));
        await PageAsync(device, History, "CA");
        await RecordAsync(Event('A', now.AddMilliseconds(10)));
        await PageAsync(device, History, "AC");
        await PageAsync(device, path + "?cursor=" + cursor, "BD");
        var next = await PageAsync(device, path + "?limit=1", "B");
        Assert.Null(await PageAsync(device, path + "?cursor=" + next, "D"));
        await PageAsync(device, Fresh, "BD");
        await PageAsync(device, Hot, "BD");
        await PageAsync(device, $"/api/posts/community/{community}", "BD");
        await PageAsync(device, $"/api/posts/author/{user}", "ABCDE");
        await PageAsync(device, "/api/posts/by-tag?tag=historytag", "ABCDE");
        Assert.Equal(HttpStatusCode.OK, (await device.GetAsync($"/api/posts/{ids['E']}")).StatusCode);
        using var other = fixture.CreateClient();
        var account = new { username = "OtherReader", password = "Synthetic reader 28" };
        await other.PostAsJsonAsync("/api/identity/accounts", account);
        (await other.PostAsJsonAsync("/api/identity/session", account)).EnsureSuccessStatusCode();
        await PageAsync(other, path, "ABCDE");
        await PageAsync(other, History, "");
        await RecordAsync(Event('D', now, "seen"), Event('B', now, "seen"));
        Assert.Null(await PageAsync(device, path, ""));
        await PageAsync(device, History, "AC");
    }

    [Fact]
    public async Task CommittedActionsSurviveHistoryFailureAndRetry()
    {
        var comment = await CreateAsync($"/api/posts/{ids['D']}/comments", new { text = "Ответ" });
        await SqlAsync("REVOKE INSERT ON reading_history.marks FROM imageboard_api");
        fixture.Telemetry.Clear();
        Assert.Equal(HttpStatusCode.InternalServerError, (await Reader.GetAsync(Fresh)).StatusCode);
        fixture.Telemetry.AssertOperations("reading_history.import", "failed");
        await SqlAsync("GRANT INSERT ON reading_history.marks TO imageboard_api");
        await PageAsync(Reader, History, "D");
        await PageAsync(Reader, Fresh, "ABCE");
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        foreach (var target in new[] { $"post/{ids['E']}", $"comment/{comment.GetProperty("id").GetGuid()}" })
        {
            var response = await Reader.PutAsJsonAsync("/api/votes/" + target, new { value = -1 }, timeout.Token);
            Assert.Equal(HttpStatusCode.Accepted, response.StatusCode);
            var expected = target.StartsWith("post") ? 'E' : 'D';
            while ((await Reader.GetFromJsonAsync<JsonElement>(History, timeout.Token))
                .GetProperty("items")[0].GetProperty("id").GetGuid() != ids[expected])
                await Task.Delay(20, timeout.Token);
        }
        await PageAsync(Reader, History, "DE");
        await PageAsync(Reader, Fresh, "ABC");
    }

    [Fact]
    public async Task HistoryResumesAtLastVisibleRowWithEqualTimesAndNoDuplicates()
    {
        foreach (var label in "FGHIJKLMNOP")
            ids[label] = (await CreateAsync("/api/posts", new { text = "HistoryMarker" + label, communityId = (Guid?)null }))
                .GetProperty("id").GetGuid();
        var now = DateTimeOffset.UtcNow;
        await RecordAsync(ids.Keys.Select(label => Event(label, now)).ToArray());
        await SqlAsync("UPDATE posts.posts SET is_hidden = true WHERE text IN ('HistoryMarkerL','HistoryMarkerJ')");
        var order = new string(ids.Where(entry => entry.Key is not ('L' or 'J'))
            .OrderByDescending(entry => entry.Value).Select(entry => entry.Key).ToArray());
        var cursor = await PageAsync(Reader, History, order[..10]);
        Assert.NotEmpty(cursor!);
        await SqlAsync($"UPDATE posts.posts SET is_hidden = true WHERE text = 'HistoryMarker{order[10]}'");
        Assert.Null(await PageAsync(Reader, History + "?cursor=" + cursor, order[11..]));
        using var other = fixture.CreateClient();
        var account = new { username = "HistoryOther", password = "Synthetic reader 29" };
        await other.PostAsJsonAsync("/api/identity/accounts", account);
        (await other.PostAsJsonAsync("/api/identity/session", account)).EnsureSuccessStatusCode();
        Assert.Equal(HttpStatusCode.BadRequest, (await other.GetAsync(History + "?cursor=" + cursor)).StatusCode);
        await PageAsync(Reader, Fresh, "");
        await PageAsync(Reader, Hot, "");
    }

    [Fact]
    public async Task EntireSeenBatchesAreSkippedBeforeTheNextPage()
    {
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand("""
            WITH added AS (
                INSERT INTO posts.posts (id, author_id, community_id, text, published_at, is_hidden)
                SELECT gen_random_uuid(), @user, @community, 'Skipped', now(), false FROM generate_series(1, 270)
                RETURNING id
            )
            INSERT INTO reading_history.marks (user_id, post_id) SELECT @user, id FROM added
            """, connection);
        command.Parameters.AddWithValue("user", user);
        command.Parameters.AddWithValue("community", community);
        await command.ExecuteNonQueryAsync();

        foreach (var path in new[] { Fresh, Hot })
        {
            fixture.Telemetry.Clear();
            var cursor = await PageAsync(Reader, path + "?limit=2", "AB");
            fixture.Telemetry.AssertOperations("reading_history.import", "success");
            Assert.InRange(fixture.Telemetry.Spans.Count(span => span.DisplayName == "postgresql.command"), 1, 45);
            Assert.Null(await PageAsync(Reader, path + "?cursor=" + cursor, "CDE"));
        }
        await PageAsync(Reader, $"/api/posts/community/{community}", "ABCD");
    }

    private object Event(char label, DateTimeOffset at, string kind = "viewed") => new { postId = ids[label], kind, at };

    private async Task RecordAsync(params object[] events)
    {
        using var response = await Reader.PostAsJsonAsync(History, new { expectedUserId = user, events });
        Assert.Equal(HttpStatusCode.NoContent, response.StatusCode);
    }

    private async Task<JsonElement> CreateAsync(string url, object value)
    {
        using var response = await Reader.PostAsJsonAsync(url, value);
        response.EnsureSuccessStatusCode();
        return await response.Content.ReadFromJsonAsync<JsonElement>();
    }

    private static async Task<string?> PageAsync(HttpClient client, string path, string labels)
    {
        using var response = await client.GetAsync(path);
        response.EnsureSuccessStatusCode();
        var page = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal(labels.Select(c => "HistoryMarker" + c),
            page.GetProperty("items").EnumerateArray().Select(p => p.GetProperty("preview").GetString()));
        return page.TryGetProperty("nextCursor", out var next) ? next.GetString() : null;
    }

    private async Task SqlAsync(string sql)
    {
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand(sql, connection);
        await command.ExecuteNonQueryAsync();
    }
}
