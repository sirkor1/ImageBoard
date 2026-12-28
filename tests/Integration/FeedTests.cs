using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using System.Text.Json.Serialization;
using Microsoft.Extensions.Logging;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed class FeedTests : IAsyncLifetime
{
    private const string Fresh = "/api/feed/fresh";
    private static readonly Guid A = Guid.Parse("00000000-0000-4000-8000-000000000002");
    private static readonly Guid B = Guid.Parse("00000000-0000-4000-8000-000000000003");
    private static readonly Guid C = Guid.Parse("00000000-0000-4000-8000-000000000001");
    private readonly IdentityPostgresFixture fixture = new();
    public Task InitializeAsync() => fixture.InitializeAsync();
    public Task DisposeAsync() => fixture.DisposeAsync();

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task MixedFeedKeepsSnapshotAcrossTiesAndRechecksVisibility(bool reverse)
    {
        using var owner = fixture.CreateClient();
        var author = await SignInAsync(owner, "author");
        using var profile = await owner.PutAsJsonAsync($"/api/users/{author}/profile",
            new { displayName = "АвторМаркер", bio = "ОписаниеМаркер" });
        profile.EnsureSuccessStatusCode();
        const string clubName = "КлубМаркер";
        using var created = await owner.PostAsJsonAsync("/api/communities", new { name = clubName, rules = "Правила" });
        var club = (await created.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("id").GetGuid();
        using var reader = fixture.CreateClient();
        await SignInAsync(reader, "reader");
        await using var db = await OpenAsync();
        await using var seed = new NpgsqlCommand("""
            INSERT INTO posts.posts (id, author_id, community_id, text, published_at, is_hidden) VALUES
            (@a, @author, CASE WHEN @reverse THEN @club END, 'A', '2026-01-01T10:00:00.123456Z', false),
            (@b, @author, CASE WHEN NOT @reverse THEN @club END, 'B', '2026-01-01T13:00:00.123456+03', false),
            (@c, @author, CASE WHEN @reverse THEN @club END, 'C', '2026-01-01T10:00:00.123457Z', false)
            """, db);
        seed.Parameters.AddWithValue("a", A);
        seed.Parameters.AddWithValue("b", B);
        seed.Parameters.AddWithValue("c", C);
        seed.Parameters.AddWithValue("author", author);
        seed.Parameters.AddWithValue("club", club);
        seed.Parameters.AddWithValue("reverse", reverse);
        Assert.Equal(3, await seed.ExecuteNonQueryAsync());

        var chronological = await ReadAsync(fixture.Client);
        Assert.Equal([C, B, A], chronological.Items.Select(item => item.Id));
        Assert.Null(chronological.NextCursor);
        var signals = fixture.Telemetry;
        signals.Clear();
        var first = await ReadAsync(reader, "?limit=2");
        Assert.Equal([C, B], first.Items.Select(item => item.Id));
        Assert.False(string.IsNullOrEmpty(first.NextCursor));
        signals.AssertOperations("feed.fresh", "success");
        signals.AssertOperations("posts.candidates", "success");
        signals.AssertOperations("posts.previews", "success");
        signals.AssertOperations("users.profile.display_names", "success");
        signals.AssertOperations("identity.usernames", "success");
        signals.AssertOperations("communities.summaries", "success");

        using var newer = await owner.PostAsJsonAsync("/api/posts", new { communityId = (Guid?)null, text = "НовыйМаркер" });
        Assert.Equal(HttpStatusCode.Created, newer.StatusCode);
        var newerId = (await newer.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("id").GetGuid();
        // Порядок относительно фиксированных дат набора не должен зависеть от часов машины.
        await using var timestamp = new NpgsqlCommand("""
            UPDATE posts.posts SET published_at = '2026-01-02T00:00:00Z' WHERE id = @id
            """, db);
        timestamp.Parameters.AddWithValue("id", newerId);
        Assert.Equal(1, await timestamp.ExecuteNonQueryAsync());
        var continuation = $"?cursor={first.NextCursor}";
        var second = await ReadAsync(reader, continuation);
        Assert.Equal(A, Assert.Single(second.Items).Id);
        Assert.Null(second.NextCursor);
        signals.AssertNoLeaks(first.NextCursor, "АвторМаркер", "ОписаниеМаркер", clubName, "НовыйМаркер", "db.query.text");

        var posts = first.Items.Concat(second.Items).ToArray();
        Assert.Equal(["C", "B", "A"], posts.Select(item => item.Preview));
        Assert.Equal(first.Items[1].PublishedAt, second.Items[0].PublishedAt);
        var list = await reader.GetFromJsonAsync<JsonElement>($"/api/posts/author/{author}");
        Assert.Equal([newerId, C, B, A],
            list.GetProperty("items").EnumerateArray().Select(p => p.GetProperty("id").GetGuid()));
        foreach (var post in posts)
        {
            Assert.Equal(new Author(author, "АвторМаркер"), post.Author);
            Assert.Equal(TimeSpan.Zero, post.PublishedAt.Offset);
            Assert.Equal((post.Id == B) != reverse ? new Community(club, clubName) : null, post.Community);
            var direct = await reader.GetFromJsonAsync<JsonElement>($"/api/posts/{post.Id}");
            Assert.Equal(post.Id, direct.GetProperty("id").GetGuid());
            Assert.Equal(post.Preview, direct.GetProperty("text").GetString());
        }

        await using var hide = new NpgsqlCommand("UPDATE posts.posts SET is_hidden = true WHERE id = @a", db);
        hide.Parameters.AddWithValue("a", A);
        Assert.Equal(1, await hide.ExecuteNonQueryAsync());
        var afterHide = await ReadAsync(fixture.Client, continuation);
        Assert.Empty(afterHide.Items);
        Assert.Null(afterHide.NextCursor);
        var refreshed = await ReadAsync(fixture.Client);
        Assert.Equal(["НовыйМаркер", "C", "B"], refreshed.Items.Select(item => item.Preview));
        Assert.Null(refreshed.NextCursor);

        var changed = first.NextCursor[..10] + (first.NextCursor[10] == 'A' ? "B" : "A") + first.NextCursor[11..];
        await AssertInvalidAsync($"cursor={changed}", "invalid_cursor");
    }

    [Fact]
    public async Task MissingReferencesAreSkippedAndLateCommitDoesNotEnterTheSnapshot()
    {
        var empty = await ReadAsync(fixture.Client);
        Assert.Empty(empty.Items);
        Assert.Null(empty.NextCursor);
        using var owner = fixture.CreateClient();
        var author = await SignInAsync(owner, "first");
        using var other = fixture.CreateClient();
        var secondAuthor = await SignInAsync(other, "second");
        await using var db = await OpenAsync();
        await using var pending = await OpenAsync();
        await using var transaction = await pending.BeginTransactionAsync();
        await using var insert = new NpgsqlCommand("""
            INSERT INTO posts.posts (id, author_id, text, published_at, is_hidden)
            VALUES (gen_random_uuid(), @author, 'Поздний', '2026-01-02', false)
            """, pending);
        insert.Parameters.AddWithValue("author", author);
        await insert.ExecuteNonQueryAsync();

        await using var seed = new NpgsqlCommand("""
            INSERT INTO posts.posts (id, author_id, community_id, text, published_at, is_hidden) VALUES
            (gen_random_uuid(), @author, NULL, 'Верхний', '2026-01-07', false),
            (gen_random_uuid(), @author, gen_random_uuid(), 'Нет сообщества', '2026-01-06', false),
            (gen_random_uuid(), gen_random_uuid(), NULL, 'Нет автора', '2026-01-05', false),
            (gen_random_uuid(), @author, NULL, 'Скрытый', '2026-01-04', true),
            (gen_random_uuid(), @other, NULL, 'Нижний', '2026-01-01', false)
            """, db);
        seed.Parameters.AddWithValue("author", author);
        seed.Parameters.AddWithValue("other", secondAuthor);
        await seed.ExecuteNonQueryAsync();
        var first = await ReadAsync(fixture.Client, "?limit=1");
        Assert.Equal("Верхний", Assert.Single(first.Items).Preview);
        Assert.NotNull(first.NextCursor);
        await transaction.CommitAsync();
        var rest = await ReadAsync(fixture.Client, $"?limit=1&cursor={first.NextCursor}");
        var last = Assert.Single(rest.Items);
        Assert.Equal("Нижний", last.Preview);
        Assert.Equal(new Author(secondAuthor, "second"), last.Author);
        Assert.Null(rest.NextCursor);

        var all = await ReadAsync(fixture.Client, "?limit=50");
        Assert.Equal(["Верхний", "Поздний", "Нижний"], all.Items.Select(item => item.Preview));
        Assert.Null(all.NextCursor);
        await using var orphan = new NpgsqlCommand("UPDATE posts.posts SET author_id = gen_random_uuid() WHERE author_id = @other", db);
        orphan.Parameters.AddWithValue("other", secondAuthor);
        await orphan.ExecuteNonQueryAsync();
        var unavailable = await ReadAsync(fixture.Client, $"?cursor={first.NextCursor}");
        Assert.Empty(unavailable.Items);
        Assert.Null(unavailable.NextCursor);
    }

    [Fact]
    public async Task DefaultPageKeepsTenPreviewsAndSkipsNewlyUnavailableCommunityOnContinuation()
    {
        using var owner = fixture.CreateClient();
        var author = await SignInAsync(owner, "author");
        using var created = await owner.PostAsJsonAsync("/api/communities", new { name = "Клуб", rules = "Правила" });
        var club = (await created.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("id").GetGuid();
        await using var db = await OpenAsync();
        await using var seed = new NpgsqlCommand("""
            INSERT INTO posts.posts (id, author_id, community_id, text, published_at, is_hidden)
            SELECT gen_random_uuid(), @author, CASE WHEN n = 2 THEN @club END,
                n::text || repeat('я', 160), '2026-01-01'::timestamptz + n * interval '1 second', false
            FROM generate_series(1, 12) AS n
            """, db);
        seed.Parameters.AddWithValue("author", author);
        seed.Parameters.AddWithValue("club", club);
        Assert.Equal(12, await seed.ExecuteNonQueryAsync());
        var first = await ReadAsync(fixture.Client);
        Assert.Equal(Enumerable.Range(3, 10).Reverse().Select(n => n.ToString().PadRight(160, 'я')),
            first.Items.Select(item => item.Preview));
        Assert.NotNull(first.NextCursor);
        var query = $"?cursor={first.NextCursor}";
        var second = await ReadAsync(fixture.Client, query);
        Assert.Equal(2, second.Items.Length);
        Assert.Equal(club, second.Items[0].Community?.Id);

        await using var orphan = new NpgsqlCommand("""
            UPDATE posts.posts SET community_id = gen_random_uuid() WHERE community_id = @club
            """, db);
        orphan.Parameters.AddWithValue("club", club);
        Assert.Equal(1, await orphan.ExecuteNonQueryAsync());
        var after = await ReadAsync(fixture.Client, query);
        Assert.Equal(second.Items[1], Assert.Single(after.Items));
        Assert.Null(after.NextCursor);
    }

    [Fact]
    public async Task InvalidParametersReturnProblemWithoutReadingOrLeakingInput()
    {
        foreach (var query in new[] { "cursor=", "cursor=PrivateMarker", "cursor=%20", "cursor=a&cursor=b" })
        {
            await AssertInvalidAsync(query, "invalid_cursor");
        }
        string[] invalidLimits =
            ["limit=", "limit=0", "limit=51", "limit=-1", "limit=PrivateMarker", "limit=2&limit=2", "limit=1%00"];
        foreach (var query in invalidLimits)
        {
            await AssertInvalidAsync(query, "invalid_limit");
        }
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task AuthorLookupFailureDoesNotReturnPartialPageOrLeakData(bool missingAccountsAccess)
    {
        using var owner = fixture.CreateClient();
        await SignInAsync(owner, "author");
        using var created = await owner.PostAsJsonAsync("/api/posts", new { communityId = (Guid?)null, text = "PrivateMarker" });
        created.EnsureSuccessStatusCode();
        await using var db = await OpenAsync();
        await using var revoke = new NpgsqlCommand(missingAccountsAccess
            ? "REVOKE SELECT ON identity.accounts FROM imageboard_api"
            : "REVOKE SELECT ON users.profiles FROM imageboard_api", db);
        await revoke.ExecuteNonQueryAsync();
        var signals = fixture.Telemetry;
        signals.Clear();
        using var response = await fixture.Client.GetAsync(Fresh);
        Assert.Equal(HttpStatusCode.InternalServerError, response.StatusCode);
        Assert.DoesNotContain("PrivateMarker", await response.Content.ReadAsStringAsync());
        signals.AssertOperations("feed.fresh", "incomplete");
        signals.AssertOperations("posts.latest", "incomplete");
        signals.AssertOperations("users.profile.display_names", "incomplete");
        signals.AssertOperations("identity.usernames", missingAccountsAccess ? "incomplete" : "success");
        Assert.Equal("RequestFailed", Assert.Single(signals.Logs, log => log.Level == LogLevel.Error).Id.Name);
        signals.AssertNoLeaks("PrivateMarker", "permission denied", "Host=", "db.query.text");
    }

    private async Task AssertInvalidAsync(string query, string reason)
    {
        var signals = fixture.Telemetry;
        signals.Clear();
        using var response = await fixture.Client.GetAsync($"{Fresh}?{query}");
        Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
        Assert.Equal("application/problem+json", response.Content.Headers.ContentType?.MediaType);
        Assert.DoesNotContain("PrivateMarker", await response.Content.ReadAsStringAsync());
        signals.AssertOperations("feed.fresh", $"rejected/{reason}");
        signals.AssertOperations("posts.latest");
        var rejection = Assert.Single(signals.Logs, log => log.Id.Id == 6001);
        Assert.Equal("FreshFeedRejected", rejection.Id.Name);
        Assert.Equal(reason, rejection.Fields["Reason"]);
        Assert.Equal(Assert.Single(signals.Spans, span => span.DisplayName == "feed.fresh").TraceId, rejection.TraceId);
        signals.AssertNoLeaks("PrivateMarker", query);
    }

    private async Task<NpgsqlConnection> OpenAsync()
    {
        var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        return db;
    }

    private static async Task<Guid> SignInAsync(HttpClient client, string username)
    {
        var credentials = new { username, password = "Sparrows over snow 27" };
        using var created = await client.PostAsJsonAsync("/api/identity/accounts", credentials);
        created.EnsureSuccessStatusCode();
        using var session = await client.PostAsJsonAsync("/api/identity/session", credentials);
        session.EnsureSuccessStatusCode();
        return (await created.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("userId").GetGuid();
    }

    private static async Task<Page> ReadAsync(HttpClient client, string query = "")
    {
        using var response = await client.GetAsync(Fresh + query);
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.True(response.Headers.CacheControl?.NoStore);
        return Assert.IsType<Page>(await response.Content.ReadFromJsonAsync<Page>());
    }

    private sealed record Page(Item[] Items, [property: JsonRequired] string? NextCursor);
    private sealed record Item(Guid Id, string Preview, DateTimeOffset PublishedAt, Author Author,
        [property: JsonRequired] Community? Community);
    private sealed record Author(Guid UserId, string DisplayName);
    private sealed record Community(Guid Id, string Name);
}
