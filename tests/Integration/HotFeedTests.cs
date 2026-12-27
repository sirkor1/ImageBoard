using System.Net;
using System.Net.Http.Json;
using System.Text.Json.Serialization;
using Microsoft.Extensions.Logging;
using Npgsql;
using Xunit;
using Xunit.Abstractions;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed class HotFeedTests(ITestOutputHelper output) : IAsyncLifetime
{
    private const string Hot = "/api/feed/hot";
    private readonly Clock clock = new();
    private IdentityPostgresFixture fixture = null!;

    public Task InitializeAsync()
    {
        fixture = new() { Clock = clock };
        return fixture.InitializeAsync();
    }

    public Task DisposeAsync() => fixture.DisposeAsync();

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task RankingIgnoresLocationAndKeepsTiesAcrossPages(bool reverse)
    {
        await SeedAsync(reverse);
        // 3: 9/8, 6: 2/2, 5 и 4: 4/4, 2: 0, 1: −1.
        var first = await ReadAsync("?limit=3");
        Assert.Equal(["3", "6", "5"], first.Items.Select(item => item.Preview));
        Assert.NotNull(first.NextCursor);
        fixture.Telemetry.AssertOperations("feed.hot", "success");
        fixture.Telemetry.AssertOperations("voting.post_scores", "success");
        fixture.Telemetry.AssertOperations("posts.previews", "success");
        fixture.Telemetry.Clear();

        await ExecuteAsync("""
            UPDATE voting.scores SET score = CASE WHEN score = 9 THEN -9 ELSE 100 END WHERE kind = 'post';
            INSERT INTO posts.posts (id, author_id, text, published_at, is_hidden)
            SELECT gen_random_uuid(), author_id, 'Поздний', '2026-01-01T10:00:00Z', false FROM posts.posts LIMIT 1;
            """);
        var query = $"?cursor={first.NextCursor}";
        var rest = await ReadAsync(query);
        Assert.Equal(["4", "2", "1"], rest.Items.Select(item => item.Preview));
        Assert.Null(rest.NextCursor);
        clock.Now = clock.Now.AddSeconds(29);
        Assert.Equal(first.Items, (await ReadAsync("?limit=3")).Items);
        var all = first.Items.Concat(rest.Items).ToArray();
        Assert.Equal(6, all.Select(item => item.Id).Distinct().Count());
        foreach (var item in all)
        {
            Assert.Equal((int.Parse(item.Preview) % 2 == 0) != reverse, item.Community is not null);
        }
        fixture.Telemetry.AssertOperations("voting.post_scores");
        fixture.Telemetry.AssertOperations("posts.candidates");
        fixture.Telemetry.AssertNoLeaks(first.NextCursor, "АвторМаркер", "КлубМаркер", "db.query.text");

        await ExecuteAsync("UPDATE posts.posts SET is_hidden = true WHERE text IN ('4', '1')");
        Assert.Equal("2", Assert.Single((await ReadAsync(query)).Items).Preview);
        await ExecuteAsync("UPDATE posts.posts SET author_id = gen_random_uuid() WHERE text = '2'");
        Assert.Empty((await ReadAsync(query)).Items);
        clock.Now = clock.Now.AddSeconds(1);
        Assert.Equal(["6", "5", "Поздний", "3"], (await ReadAsync()).Items.Select(item => item.Preview));
        clock.Now = clock.Now.AddSeconds(269);
        Assert.Empty((await ReadAsync(query)).Items);
        clock.Now = clock.Now.AddSeconds(1);
        await RejectAsync(query, HttpStatusCode.Gone, "snapshot_expired");
    }

    [Fact]
    public async Task FractionalHoursPreserveExactTiesAndNegativeScoresDoNotImproveWithAge()
    {
        await ExecuteAsync("""
            INSERT INTO identity.accounts VALUES (@author, 'Reader', 'READER', 'dummy');
            INSERT INTO posts.posts (id, author_id, text, published_at, is_hidden)
            SELECT lpad(n::text, 32, '0')::uuid, @author, n::text,
                   '2026-01-01T10:00:00Z'::timestamptz - minutes * interval '1 minute', false
            FROM (VALUES (1, 1), (2, 122), (3, 0), (4, 600), (5, -120)) AS data(n, minutes);
            INSERT INTO voting.scores SELECT 'post', id, CASE text WHEN '1' THEN 12 WHEN '2' THEN 24
                WHEN '3' THEN -1 WHEN '4' THEN -2 ELSE 10 END FROM posts.posts;
            """);
        // 12 × 60 / 121 = 24 × 60 / 242. При равной оценке выигрывает более свежая запись.
        Assert.Equal(["1", "2", "5", "3", "4"], (await ReadAsync()).Items.Select(i => i.Preview));
    }

    [Fact]
    public async Task InvalidQueriesAndCursorsFromAnotherFeedAreRejected()
    {
        await SeedAsync(false);
        var first = await ReadAsync("?limit=1");
        Assert.NotNull(first.NextCursor);
        var other = await fixture.Client.GetFromJsonAsync<Page>("/api/feed/fresh?limit=1");
        Assert.NotNull(other?.NextCursor);
        foreach (var query in new[] { "?limit=0", "?limit=51", "?limit=1%00", "?limit=2&limit=2", "?limit=" })
            await RejectAsync(query, HttpStatusCode.BadRequest, "invalid_limit");
        foreach (var query in new[] { "?cursor=", "?cursor=PrivateMarker", "?cursor=a&cursor=b",
            $"?cursor={other.NextCursor}", $"?cursor={first.NextCursor[..10]}x{first.NextCursor[11..]}x" })
            await RejectAsync(query, HttpStatusCode.BadRequest, "invalid_cursor");
        using var fresh = await fixture.Client.GetAsync($"/api/feed/fresh?cursor={first.NextCursor}");
        Assert.Equal(HttpStatusCode.BadRequest, fresh.StatusCode);
    }

    [Fact]
    public async Task FailedRankingDoesNotPublishPartialSnapshot()
    {
        await SeedAsync(false);
        await ExecuteAsync("REVOKE SELECT ON voting.scores FROM imageboard_api");
        using var response = await fixture.Client.GetAsync(Hot);
        Assert.Equal(HttpStatusCode.InternalServerError, response.StatusCode);
        fixture.Telemetry.AssertOperations("feed.hot", "incomplete");
        fixture.Telemetry.AssertOperations("voting.post_scores", "incomplete");
        fixture.Telemetry.AssertOperations("posts.previews");
        Assert.Equal("RequestFailed", Assert.Single(fixture.Telemetry.Logs, l => l.Level == LogLevel.Error).Id.Name);
        fixture.Telemetry.AssertNoLeaks("permission denied", "Host=", "db.query.text");
        await ExecuteAsync("GRANT SELECT ON voting.scores TO imageboard_api");
        Assert.Equal("3", (await ReadAsync()).Items[0].Preview);
    }

    [Fact]
    public async Task ConcurrentReadersShareBatchesAndFillPageAcrossUnavailablePosts()
    {
        await ExecuteAsync("""
            INSERT INTO identity.accounts VALUES (@author, 'Reader', 'READER', 'dummy');
            INSERT INTO posts.posts (id, author_id, text, published_at, is_hidden)
            SELECT lpad(n::text, 32, '0')::uuid, @author, n::text, '2026-01-01T00:00:00Z', false
            FROM generate_series(1, 1060) n;
            """);
        var pages = await Task.WhenAll(ReadAsync(), ReadAsync());
        foreach (var page in pages)
            Assert.Equal(Enumerable.Range(1051, 10).Reverse().Select(n => n.ToString()), page.Items.Select(i => i.Preview));
        fixture.Telemetry.AssertOperations("voting.post_scores", "success", "success");
        fixture.Telemetry.AssertOperations("posts.candidates", "success", "success");
        AssertCommandCount("cold + shared", 12);
        fixture.Telemetry.Clear();
        var first = await ReadAsync("?limit=50");
        Assert.Equal(50, first.Items.Length);
        Assert.NotNull(first.NextCursor);
        AssertCommandCount("warm", 3);
        await ExecuteAsync("UPDATE posts.posts SET community_id = gen_random_uuid() WHERE text::int > 10");
        fixture.Telemetry.Clear();
        var rest = await ReadAsync($"?cursor={first.NextCursor}");
        Assert.Equal(Enumerable.Range(1, 10).Reverse().Select(n => n.ToString()), rest.Items.Select(i => i.Preview));
        Assert.Null(rest.NextCursor);
        AssertCommandCount("skip 1000", 20);
    }

    private void AssertCommandCount(string scenario, int maximum)
    {
        int count = fixture.Telemetry.Spans.Count(span => span.DisplayName == "postgresql.command");
        output.WriteLine($"{scenario}: {count} SQL");
        Assert.InRange(count, 1, maximum);
    }

    private async Task RejectAsync(string query, HttpStatusCode status, string reason)
    {
        fixture.Telemetry.Clear();
        using var response = await fixture.Client.GetAsync(Hot + query);
        Assert.Equal(status, response.StatusCode);
        Assert.Equal("application/problem+json", response.Content.Headers.ContentType?.MediaType);
        fixture.Telemetry.AssertOperations("feed.hot", $"rejected/{reason}");
        fixture.Telemetry.AssertOperations("posts.previews");
        var rejection = Assert.Single(fixture.Telemetry.Logs, l => l.Id.Name == "HotFeedRejected");
        Assert.Equal(reason, rejection.Fields["Reason"]);
        Assert.Equal(Assert.Single(fixture.Telemetry.Spans, s => s.DisplayName == "feed.hot").TraceId, rejection.TraceId);
        fixture.Telemetry.AssertNoLeaks("PrivateMarker", query);
    }

    private async Task<Page> ReadAsync(string query = "")
    {
        using var response = await fixture.Client.GetAsync(Hot + query);
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.True(response.Headers.CacheControl?.NoStore);
        return Assert.IsType<Page>(await response.Content.ReadFromJsonAsync<Page>());
    }

    private Task SeedAsync(bool reverse) => ExecuteAsync("""
        INSERT INTO identity.accounts VALUES (@author, 'АвторМаркер', 'AUTHOR', 'dummy');
        INSERT INTO communities.communities VALUES (@club, 'КлубМаркер', 'CLUB', 'Правила');
        INSERT INTO posts.posts (id, author_id, community_id, text, published_at, is_hidden)
        SELECT lpad(n::text, 32, '0')::uuid, @author, CASE WHEN (n % 2 = 0) <> @reverse THEN @club END,
               n::text, '2026-01-01T10:00:00Z'::timestamptz - age_hours * interval '1 hour', false
        FROM (VALUES (1, 0), (2, 0), (3, 6), (4, 2), (5, 2), (6, 0)) AS data(n, age_hours);
        INSERT INTO voting.scores SELECT 'post', id, CASE text WHEN '6' THEN 2 WHEN '3' THEN 9
            WHEN '1' THEN -1 ELSE 4 END FROM posts.posts WHERE text <> '2';
        INSERT INTO voting.scores SELECT 'comment', id, 1000 FROM posts.posts WHERE text = '2';
        """, reverse);

    private async Task ExecuteAsync(string sql, bool reverse = false)
    {
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var command = new NpgsqlCommand(sql, db);
        command.Parameters.AddWithValue("author", Guid.Parse("00000000-0000-4000-8000-000000000001"));
        command.Parameters.AddWithValue("club", Guid.Parse("00000000-0000-4000-8000-000000000002"));
        command.Parameters.AddWithValue("reverse", reverse);
        await command.ExecuteNonQueryAsync();
    }

    private sealed class Clock : TimeProvider
    {
        internal DateTimeOffset Now { get; set; } = new(2026, 1, 1, 10, 0, 0, TimeSpan.Zero);
        public override DateTimeOffset GetUtcNow() => Now;
    }

    private sealed record Page(Item[] Items, [property: JsonRequired] string? NextCursor);
    private sealed record Item(Guid Id, string Preview, [property: JsonRequired] Community? Community);
    private sealed record Community(Guid Id);
}
