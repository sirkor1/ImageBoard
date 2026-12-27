using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.Extensions.Logging;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed partial class PostTests(IdentityPostgresFixture fixture) : IClassFixture<IdentityPostgresFixture>
{
    private const string Posts = "/api/posts";
    private const string Choices = "/api/communities/publishable";
    private const string Text = "PrivateMarker\n<b>Обсуждение</b>";

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task ExpectedUserProtectsPostCreation(bool inCommunity)
    {
        const string header = "X-Expected-User-Id";
        using var client = fixture.CreateClient();
        var userId = await SignInAsync(client);
        Guid? communityId = inCommunity ? await CreateCommunityAsync(client, $"Клуб {Guid.NewGuid()}") : null;
        var payload = new { communityId, text = Text };
        var before = await CountAsync();
        var signals = fixture.Telemetry;
        using var previous = fixture.CreateClient();
        var other = (await SignInAsync(previous)).ToString();
        var session = await fixture.SessionIdAsync(userId);
        signals.Clear();
        client.DefaultRequestHeaders.Add(header, other);
        using var conflict = await client.PostAsJsonAsync(Posts, payload);
        Assert.Equal(HttpStatusCode.Conflict, conflict.StatusCode);
        Assert.Equal("account_changed", (await conflict.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("code").GetString());
        Assert.Equal("account_changed", Assert.Single(signals.Logs, log => log.Id.Id == 5002).Fields["Reason"]);
        signals.AssertNoLeaks("PrivateMarker", other, userId.ToString(), session.ToString(), session.ToString("N"));
        foreach (var values in new[]
        {
            new[] { "invalid" }, new[] { Guid.Empty.ToString() },
            new[] { userId.ToString(), userId.ToString() }, new[] { userId.ToString(), "" }
        })
        {
            client.DefaultRequestHeaders.Remove(header);
            client.DefaultRequestHeaders.Add(header, values);
            using var invalid = await client.PostAsJsonAsync(Posts, payload);
            Assert.Equal(HttpStatusCode.BadRequest, invalid.StatusCode);
        }
        Assert.Equal(before, await CountAsync());
        signals.AssertOperations("communities.can_publish");
        client.DefaultRequestHeaders.Remove(header);
        client.DefaultRequestHeaders.Add(header, userId.ToString());
        using var created = await client.PostAsJsonAsync(Posts, payload);
        var id = await ReadIdAsync(created);
        Assert.Equal($"{Posts}/{id}", created.Headers.Location?.AbsolutePath);
        Assert.Equal(before + 1, await CountAsync());
        signals.AssertOperations("posts.create", "rejected/account_changed", "success");
    }

    [Fact]
    public async Task PersonalPostNeedsOnlySessionAndIsVisibleOnProfileAndByLinkUntilHidden()
    {
        using var owner = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        var authorId = await SignInAsync(owner);
        var list = $"{Posts}/author/{authorId}";
        var payload = new { communityId = (Guid?)null, text = Text, authorId = Guid.NewGuid(), isHidden = true };
        using var anonymous = await guest.PostAsJsonAsync(Posts, payload);
        Assert.Equal(HttpStatusCode.Unauthorized, anonymous.StatusCode);
        Assert.Empty((await ReadPageAsync(guest, list)).Items);

        var signals = fixture.Telemetry;
        signals.Clear();
        using var created = await owner.PostAsJsonAsync(Posts, payload);
        var id = await ReadIdAsync(created);
        Assert.Equal($"{Posts}/{id}", created.Headers.Location?.AbsolutePath);
        var post = await guest.GetFromJsonAsync<JsonElement>(created.Headers.Location);
        Assert.Equal(id, post.GetProperty("id").GetGuid());
        Assert.Equal(authorId, post.GetProperty("author").GetProperty("userId").GetGuid());
        Assert.Empty(post.GetProperty("tags").EnumerateArray());
        Assert.Equal(Text, post.GetProperty("text").GetString());
        Assert.Equal(JsonValueKind.Null, post.GetProperty("community").ValueKind);
        using var profile = await guest.GetAsync(list);
        Assert.True(profile.Headers.CacheControl?.NoStore);
        var page = await profile.Content.ReadFromJsonAsync<JsonElement>();
        Assert.False(page.GetProperty("hasMore").GetBoolean());
        var preview = Assert.Single(page.GetProperty("items").EnumerateArray());
        Assert.Equal(JsonValueKind.Null, preview.GetProperty("community").ValueKind);
        Assert.Equal(id, preview.GetProperty("id").GetGuid());
        Assert.Equal(Text, preview.GetProperty("preview").GetString());
        Assert.Equal(post.GetProperty("publishedAt").GetDateTimeOffset(), preview.GetProperty("publishedAt").GetDateTimeOffset());

        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var hide = new NpgsqlCommand("UPDATE posts.posts SET is_hidden = true WHERE id = @id AND community_id IS NULL", connection);
        hide.Parameters.AddWithValue("id", id);
        Assert.Equal(1, await hide.ExecuteNonQueryAsync());
        Assert.Empty((await ReadPageAsync(owner, list)).Items);
        using var denied = await guest.GetAsync(created.Headers.Location);
        Assert.Equal(HttpStatusCode.NotFound, denied.StatusCode);
        signals.AssertOperations("posts.create", "success");
        signals.AssertOperations("posts.get", "success", "rejected/not_found");
        signals.AssertOperations("posts.author", "success", "success");
        signals.AssertOperations("communities.can_publish");
        signals.AssertOperations("communities.summary");
        signals.AssertOperations("communities.summaries");
        signals.AssertNoLeaks("PrivateMarker", "db.query.text");
    }

    [Fact]
    public async Task GuestReadsOnlyPublicCommunityPostsAcrossEqualTimestamps()
    {
        using var owner = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        var author = await SignInAsync(owner);
        var community = await CreateCommunityAsync(owner, "Клуб видимых постов");
        var other = await CreateCommunityAsync(owner, "Другое сообщество");
        var list = $"{Posts}/community/{community}";
        using var denied = await guest.PostAsJsonAsync(Posts, new { communityId = community, text = Text });
        Assert.Equal(HttpStatusCode.Unauthorized, denied.StatusCode);
        Assert.Empty((await ReadPageAsync(guest, list)).Items);
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand("""
            INSERT INTO posts.posts (id, author_id, community_id, text, published_at, is_hidden)
            SELECT ('84000000-0000-4000-8000-' || lpad(n::text, 12, '0'))::uuid,
                CASE WHEN n = 15 THEN gen_random_uuid() ELSE @author END,
                CASE WHEN n = 16 THEN @other WHEN n <> 17 THEN @community END,
                'PrivateMarker' || n, '2026-01-01T00:00:00.123456Z', n = 14
            FROM generate_series(1, 17) n
            """, connection);
        command.Parameters.AddWithValue("author", author);
        command.Parameters.AddWithValue("community", community);
        command.Parameters.AddWithValue("other", other);
        await command.ExecuteNonQueryAsync();
        fixture.Telemetry.Clear();
        using var first = await guest.GetAsync(list);
        Assert.True(first.Headers.CacheControl?.NoStore);
        var page = await first.Content.ReadFromJsonAsync<JsonElement>();
        Assert.True(page.GetProperty("hasMore").GetBoolean());
        var items = page.GetProperty("items").EnumerateArray().ToArray();
        Assert.Equal(Enumerable.Range(4, 10).Reverse().Select(n => $"PrivateMarker{n}"),
            items.Select(item => item.GetProperty("preview").GetString()));
        Assert.All(items, item =>
        {
            Assert.Equal(author, item.GetProperty("author").GetProperty("userId").GetGuid());
            Assert.Equal(community, item.GetProperty("community").GetProperty("id").GetGuid());
        });
        var time = Uri.EscapeDataString(items[^1].GetProperty("publishedAt").GetString()!);
        var id = items[^1].GetProperty("id").GetGuid();
        command.CommandText = "UPDATE posts.posts SET is_hidden = true WHERE community_id = @community AND text = 'PrivateMarker2'";
        Assert.Equal(1, await command.ExecuteNonQueryAsync());
        var tail = await ReadPageAsync(guest, $"{list}?beforePublishedAt={time}&beforeId={id}");
        Assert.False(tail.HasMore);
        Assert.Equal(["PrivateMarker3", "PrivateMarker1"], tail.Items.Select(item => item.Preview));
        using var invalid = await guest.GetAsync($"{list}?beforeId={id}");
        Assert.Equal(HttpStatusCode.BadRequest, invalid.StatusCode);
        using var missing = await guest.GetAsync($"{Posts}/community/{Guid.NewGuid()}");
        Assert.Equal(HttpStatusCode.NotFound, missing.StatusCode);
        fixture.Telemetry.AssertOperations("posts.community", "success", "success", "rejected/not_found");
        fixture.Telemetry.AssertNoLeaks("PrivateMarker", "Клуб видимых постов", "db.query.text");
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task FailedPostListReturnsAnErrorInsteadOfAnEmptyPage(bool community)
    {
        using var owner = fixture.CreateClient();
        var authorId = await SignInAsync(owner);
        var path = community ? $"{Posts}/community/{await CreateCommunityAsync(owner, "Клуб ошибок")}" : $"{Posts}/author/{authorId}";
        using var created = await owner.PostAsJsonAsync(Posts, new { communityId = (Guid?)null, text = Text });
        Assert.Equal(HttpStatusCode.Created, created.StatusCode);
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand("REVOKE SELECT ON posts.posts FROM imageboard_api", connection);
        await command.ExecuteNonQueryAsync();
        var signals = fixture.Telemetry;
        signals.Clear();
        try
        {
            using var result = await owner.GetAsync(path);
            Assert.Equal(HttpStatusCode.InternalServerError, result.StatusCode);
            Assert.DoesNotContain("PrivateMarker", await result.Content.ReadAsStringAsync());
            signals.AssertOperations(community ? "posts.community" : "posts.author", "incomplete");
            Assert.Equal("RequestFailed", Assert.Single(signals.Logs, log => log.Level == LogLevel.Error).Id.Name);
            signals.AssertNoLeaks("PrivateMarker", "permission denied", "Host=", "db.query.text");
        }
        finally
        {
            command.CommandText = "GRANT SELECT ON posts.posts TO imageboard_api";
            await command.ExecuteNonQueryAsync();
        }
    }

    [Fact]
    public async Task AuthorVisitorAndGuestReadTheSameMixedProfileUntilCommunityPostIsHidden()
    {
        using var owner = fixture.CreateClient();
        using var visitor = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        var authorId = await SignInAsync(owner);
        await SignInAsync(visitor);
        const string name = "Клуб в профиле";
        var communityId = await CreateCommunityAsync(owner, name);
        using var first = await owner.PostAsJsonAsync(Posts, new { communityId, text = Text });
        var firstId = await ReadIdAsync(first);
        using var second = await owner.PostAsJsonAsync(Posts, new { communityId = (Guid?)null, text = "Заметка" });
        var secondId = await ReadIdAsync(second);
        using var unrelated = await visitor.PostAsJsonAsync(Posts, new { communityId = (Guid?)null, text = "Чужой" });
        Assert.Equal(HttpStatusCode.Created, unrelated.StatusCode);

        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand(
            "UPDATE posts.posts SET published_at = '2020-01-01T00:00:00Z' WHERE id = @id", connection);
        command.Parameters.AddWithValue("id", firstId);
        Assert.Equal(1, await command.ExecuteNonQueryAsync());
        var list = $"{Posts}/author/{authorId}";
        var signals = fixture.Telemetry;
        signals.Clear();
        foreach (var reader in new[] { owner, visitor, guest })
        {
            var page = await ReadPageAsync(reader, list);
            Assert.False(page.HasMore);
            Assert.Collection(page.Items,
                item =>
                {
                    Assert.Equal(secondId, item.Id);
                    Assert.Equal("Заметка", item.Preview);
                    Assert.Null(item.Community);
                },
                item =>
                {
                    Assert.Equal(firstId, item.Id);
                    Assert.Equal(Text, item.Preview);
                    Assert.Equal(new Choice(communityId, name), item.Community);
                });
            foreach (var item in page.Items)
            {
                var post = await reader.GetFromJsonAsync<JsonElement>($"{Posts}/{item.Id}");
                Assert.Equal(item.Id, post.GetProperty("id").GetGuid());
                Assert.Equal(authorId, post.GetProperty("author").GetProperty("userId").GetGuid());
                Assert.Equal(item.Community, post.GetProperty("community").Deserialize<Choice>(JsonSerializerOptions.Web));
            }
        }

        command.CommandText = "UPDATE posts.posts SET is_hidden = true WHERE id = @id";
        Assert.Equal(1, await command.ExecuteNonQueryAsync());
        foreach (var reader in new[] { owner, visitor, guest })
        {
            Assert.Equal(secondId, Assert.Single((await ReadPageAsync(reader, list)).Items).Id);
            using var hidden = await reader.GetAsync(first.Headers.Location);
            Assert.Equal(HttpStatusCode.NotFound, hidden.StatusCode);
        }
        signals.AssertOperations("posts.author", "success", "success", "success", "success", "success", "success");
        signals.AssertOperations("communities.summaries", "success", "success", "success");
        signals.AssertNoLeaks("PrivateMarker", name, "Заметка", "db.query.text");
    }

    [Fact]
    public async Task MixedPagesSkipMissingCommunitiesAndUseTheExactTimeAndIdOfTheLastVisiblePost()
    {
        using var author = fixture.CreateClient();
        var authorId = await SignInAsync(author);
        var communityId = await CreateCommunityAsync(author, "Клуб на границе страниц");
        var list = $"{Posts}/author/{authorId}";
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var insert = new NpgsqlCommand("""
            INSERT INTO posts.posts (id, author_id, community_id, text, published_at, is_hidden)
            SELECT lpad(n::text, 32, '0')::uuid,
                CASE WHEN n = 16 THEN gen_random_uuid() ELSE @author END,
                CASE WHEN n = 15 THEN gen_random_uuid() WHEN n % 2 = 0 THEN @community END,
                n::text || repeat('я', 180), '2026-01-01T00:00:00.123456Z', n = 14
            FROM generate_series(1, 16) n
            """, connection);
        insert.Parameters.AddWithValue("author", authorId);
        insert.Parameters.AddWithValue("community", communityId);
        await insert.ExecuteNonQueryAsync();
        fixture.Telemetry.Clear();
        var page = await ReadPageAsync(author, list);
        Assert.True(page.HasMore);
        Assert.Equal(Enumerable.Range(4, 10).Reverse().Select(n => n.ToString().PadRight(160, 'я')),
            page.Items.Select(item => item.Preview));
        Assert.Equal(communityId, page.Items[^1].Community?.Id);
        fixture.Telemetry.AssertOperations("communities.summaries", "success", "success");

        var last = page.Items[^1];
        var next = $"{list}?beforePublishedAt={Uri.EscapeDataString(last.PublishedAt.ToString("O"))}&beforeId={last.Id}";
        using var newer = await author.PostAsJsonAsync(Posts, new { communityId, text = "Новее первой страницы" });
        Assert.Equal(HttpStatusCode.Created, newer.StatusCode);
        insert.CommandText = "UPDATE posts.posts SET is_hidden = true WHERE author_id = @author AND text LIKE '2я%'";
        Assert.Equal(1, await insert.ExecuteNonQueryAsync());
        var tail = await ReadPageAsync(author, next);
        Assert.False(tail.HasMore);
        Assert.Equal(new[] { "3", "1" }, tail.Items.Select(item => item.Preview[..1]));
        Assert.All(tail.Items, item => Assert.Null(item.Community));
        using var missing = await author.GetAsync($"{Posts}/author/{Guid.NewGuid()}");
        Assert.Equal(HttpStatusCode.NotFound, missing.StatusCode);
        fixture.Telemetry.AssertOperations("posts.author", "success", "success", "rejected/not_found");
    }

    [Theory]
    [InlineData("beforeId=17f0ac13-e458-44bc-9702-0ae200011630")]
    [InlineData("beforeId=")]
    [InlineData("beforePublishedAt=&beforeId=")]
    [InlineData("beforePublishedAt=2026-01-01&beforeId=17f0ac13-e458-44bc-9702-0ae200011630")]
    [InlineData("beforePublishedAt=2026-01-01T10:00:00&beforeId=17f0ac13-e458-44bc-9702-0ae200011630")]
    [InlineData("beforePublishedAt=2026-01-01T10:00:00Z&beforeId=17f0ac13-e458-44bc-9702-0ae200011630&beforeId=bad")]
    [InlineData("beforePublishedAt=2026-01-01T10:00:00Z&beforePublishedAt=bad&beforeId=17f0ac13-e458-44bc-9702-0ae200011630")]
    [InlineData("beforePublishedAt=2026-01-01T00:00:00Z")]
    [InlineData("beforePublishedAt=bad&beforeId=invalid")]
    [InlineData("beforePublishedAt=2026-01-01T00:00:00Z&beforeId=00000000-0000-0000-0000-000000000000")]
    public async Task InvalidPageBoundaryIsRejectedBeforeReading(string query)
    {
        using var guest = fixture.CreateClient();
        fixture.Telemetry.Clear();
        using var response = await guest.GetAsync($"{Posts}/author/{Guid.NewGuid()}?{query}");
        Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
        fixture.Telemetry.AssertOperations("posts.author");
    }

    [Theory]
    [InlineData("2026-01-01T00:00:00Z")]
    [InlineData("2026-01-01T03:00:00.123456%2B03:00")]
    public async Task PageBoundaryUsesTheSuppliedUtcOffset(string timestamp)
    {
        using var owner = fixture.CreateClient();
        var authorId = await SignInAsync(owner);
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var insert = new NpgsqlCommand("""
            INSERT INTO posts.posts (id, author_id, community_id, text, published_at, is_hidden) VALUES
                (gen_random_uuid(), @author, NULL, 'Раньше', '2025-12-31T23:59:59Z', false),
                (gen_random_uuid(), @author, NULL, 'Позже', '2026-01-01T00:00:01Z', false)
            """, connection);
        insert.Parameters.AddWithValue("author", authorId);
        await insert.ExecuteNonQueryAsync();
        var page = await ReadPageAsync(owner, $"{Posts}/author/{authorId}?beforePublishedAt={timestamp}&beforeId={Guid.NewGuid()}");
        Assert.Equal("Раньше", Assert.Single(page.Items).Preview);
        Assert.False(page.HasMore);
    }

    [Fact]
    public async Task MemberPublishesAsSessionAuthorAndGuestReadsCurrentProfileAtLocation()
    {
        using var owner = fixture.CreateClient();
        using var member = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        var ownerId = await SignInAsync(owner);
        var memberId = await SignInAsync(member);
        const string name = "Клуб читателей";
        var communityId = await CreateCommunityAsync(owner, name);
        var membership = $"/api/communities/{communityId}/membership";
        using var joined = await member.PutAsync(membership, null);
        Assert.Equal(HttpStatusCode.NoContent, joined.StatusCode);

        var signals = fixture.Telemetry;
        signals.Clear();
        using var created = await member.PostAsJsonAsync(Posts, new
        {
            communityId, text = $"  {Text}  ", authorId = ownerId, userId = ownerId, isHidden = true
        });
        var id = await ReadIdAsync(created);
        Assert.Equal($"{Posts}/{id}", created.Headers.Location?.AbsolutePath);
        using var updated = await member.PutAsJsonAsync($"/api/users/{memberId}/profile",
            new { displayName = "АвторМаркер", bio = "ОписаниеМаркер" });
        Assert.Equal(HttpStatusCode.OK, updated.StatusCode);
        using var left = await member.DeleteAsync(membership);
        Assert.Equal(HttpStatusCode.NoContent, left.StatusCode);

        using var read = await guest.GetAsync(created.Headers.Location);
        Assert.Equal(HttpStatusCode.OK, read.StatusCode);
        Assert.True(read.Headers.CacheControl?.NoStore);
        var post = await read.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal(6, post.EnumerateObject().Count());
        Assert.Empty(post.GetProperty("tags").EnumerateArray());
        Assert.Equal(id, post.GetProperty("id").GetGuid());
        Assert.Equal(Text, post.GetProperty("text").GetString());
        Assert.Equal(TimeSpan.Zero, post.GetProperty("publishedAt").GetDateTimeOffset().Offset);
        var author = post.GetProperty("author");
        Assert.Equal(2, author.EnumerateObject().Count());
        Assert.Equal(memberId, author.GetProperty("userId").GetGuid());
        Assert.Equal("АвторМаркер", author.GetProperty("displayName").GetString());
        Assert.Equal(new Choice(communityId, name), post.GetProperty("community").Deserialize<Choice>(JsonSerializerOptions.Web));

        signals.AssertOperations("posts.create", "success");
        signals.AssertOperations("communities.can_publish", "success");
        signals.AssertOperations("posts.get", "success");
        signals.AssertOperations("communities.summary", "success");
        signals.AssertOperations("users.profile.get", "success");
        var published = Assert.Single(signals.Logs, log => log.Id.Id == 5001);
        Assert.Equal("PostPublished", published.Id.Name);
        Assert.Equal(Assert.Single(signals.Spans, s => s.DisplayName == "posts.create").TraceId, published.TraceId);
        signals.AssertNoLeaks("PrivateMarker", name, "АвторМаркер", "ОписаниеМаркер", "db.query.text", "Host=");
    }

    [Fact]
    public async Task ChoicesArePersonalAndLosingMembershipPreventsPublishing()
    {
        using var owner = fixture.CreateClient();
        using var member = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        using var anonymous = await guest.GetAsync(Choices);
        Assert.Equal(HttpStatusCode.Unauthorized, anonymous.StatusCode);
        var ownerId = await SignInAsync(owner);
        await SignInAsync(member);
        var club = await CreateCommunityAsync(owner, "Кино");
        var other = await CreateCommunityAsync(member, "Аниме");
        var membership = $"/api/communities/{club}/membership";
        using var joined = await member.PutAsync(membership, null);
        Assert.Equal(HttpStatusCode.NoContent, joined.StatusCode);

        var signals = fixture.Telemetry;
        signals.Clear();
        using var choices = await member.GetAsync(Choices);
        Assert.Equal(HttpStatusCode.OK, choices.StatusCode);
        Assert.True(choices.Headers.CacheControl?.NoStore);
        Assert.Equal([new Choice(other, "Аниме"), new Choice(club, "Кино")],
            Assert.IsType<Choice[]>(await choices.Content.ReadFromJsonAsync<Choice[]>()));
        Assert.Equal([new Choice(club, "Кино")], Assert.IsType<Choice[]>(await owner.GetFromJsonAsync<Choice[]>(Choices)));
        using var left = await member.DeleteAsync(membership);
        Assert.Equal(HttpStatusCode.NoContent, left.StatusCode);
        Assert.Equal([new Choice(other, "Аниме")], Assert.IsType<Choice[]>(await member.GetFromJsonAsync<Choice[]>(Choices)));
        signals.AssertOperations("communities.publishable", "success", "success", "success");

        var before = await CountAsync();
        foreach (var communityId in new[] { club, Guid.NewGuid() })
        {
            using var response = await member.PostAsJsonAsync(Posts, new { communityId, text = Text, authorId = ownerId });
            Assert.Equal(HttpStatusCode.Forbidden, response.StatusCode);
            Assert.Equal("application/problem+json", response.Content.Headers.ContentType?.MediaType);
        }
        Assert.Equal(before, await CountAsync());
        signals.AssertOperations("posts.create", "rejected/publishing_denied", "rejected/publishing_denied");
        signals.AssertOperations("communities.can_publish", "rejected/not_member", "rejected/not_found");
        var denials = signals.Logs.Where(log => log.Id.Id == 5002).ToArray();
        Assert.Equal(2, denials.Length);
        Assert.All(denials, log =>
        {
            Assert.Equal("PostPublishingDenied", log.Id.Name);
            Assert.Equal("publishing_denied", log.Fields["Reason"]);
        });
        signals.AssertNoLeaks("PrivateMarker");
    }

    [Fact]
    public async Task AnonymousOrInvalidRequestsNeverStartPublishing()
    {
        using var client = fixture.CreateClient();
        var before = await CountAsync();
        using var guest = await client.PostAsJsonAsync(Posts, new { communityId = Guid.NewGuid(), text = Text });
        Assert.Equal(HttpStatusCode.Unauthorized, guest.StatusCode);
        await SignInAsync(client);
        Assert.Empty((await client.GetFromJsonAsync<Choice[]>(Choices))!);
        var communityId = await CreateCommunityAsync(client, "Проверка текста");
        fixture.Telemetry.Clear();
        using var plain = await client.PostAsync(Posts, new StringContent(Text));
        Assert.Equal(HttpStatusCode.UnsupportedMediaType, plain.StatusCode);
        object[] invalid =
        [
            new { text = Text }, new { communityId = Guid.Empty, text = Text }, new { communityId },
            new { communityId = (Guid?)null, text = " " }, new { communityId = "bad-id", text = Text },
            new { communityId, text = (string?)null }, new { communityId, text = "" },
            new { communityId, text = " \t\n" }, new { communityId, text = "\u200B\uFEFF" },
            new { communityId, text = "До\0после" }, new { communityId, text = "До\uFFFEпосле" },
            new { communityId, text = "📚".PadRight(10_001, 'я') }
        ];
        foreach (var request in invalid)
        {
            using var result = await client.PostAsJsonAsync(Posts, request);
            Assert.Equal(HttpStatusCode.BadRequest, result.StatusCode);
            Assert.Equal("application/problem+json", result.Content.Headers.ContentType?.MediaType);
        }
        Assert.Equal(before, await CountAsync());
        fixture.Telemetry.AssertOperations("posts.create");
        fixture.Telemetry.AssertOperations("communities.can_publish");
    }

    [Fact]
    public async Task HiddenPostIsUnavailableEvenToAuthorAfterSuccessfulRead()
    {
        using var owner = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        await SignInAsync(owner);
        var communityId = await CreateCommunityAsync(owner, "Длинные тексты");
        var text = "📚".PadRight(10_000, 'я');
        using var response = await owner.PostAsJsonAsync(Posts, new { communityId, text });
        var id = await ReadIdAsync(response);
        var path = $"{Posts}/{id}";
        var visible = await guest.GetFromJsonAsync<JsonElement>(path);
        Assert.Equal(text, visible.GetProperty("text").GetString());

        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var hide = new NpgsqlCommand("UPDATE posts.posts SET is_hidden = true WHERE id = @id", connection);
        hide.Parameters.AddWithValue("id", id);
        Assert.Equal(1, await hide.ExecuteNonQueryAsync());
        fixture.Telemetry.Clear();
        foreach (var (reader, url) in new[] { (guest, path), (owner, path), (guest, $"{Posts}/{Guid.NewGuid()}") })
        {
            using var denied = await reader.GetAsync(url);
            Assert.Equal(HttpStatusCode.NotFound, denied.StatusCode);
            Assert.True(denied.Headers.CacheControl?.NoStore);
            Assert.Equal("application/problem+json", denied.Content.Headers.ContentType?.MediaType);
            Assert.DoesNotContain(text, await denied.Content.ReadAsStringAsync());
        }
        fixture.Telemetry.AssertOperations("posts.get", "rejected/not_found", "rejected/not_found", "rejected/not_found");
        fixture.Telemetry.AssertOperations("communities.summary");
        fixture.Telemetry.AssertOperations("users.profile.get");
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task BrokenPublicReferenceDoesNotExposePost(bool missingAuthor)
    {
        using var client = fixture.CreateClient();
        var authorId = await SignInAsync(client);
        var communityId = await CreateCommunityAsync(client, $"Связь {missingAuthor}");
        var id = Guid.NewGuid();
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand("""
            INSERT INTO posts.posts (id, author_id, community_id, text, published_at, is_hidden)
            VALUES (@id, @author, @community, @text, now(), false)
            """, connection);
        command.Parameters.AddWithValue("id", id);
        command.Parameters.AddWithValue("author", missingAuthor ? Guid.NewGuid() : authorId);
        command.Parameters.AddWithValue("community", missingAuthor ? communityId : Guid.NewGuid());
        command.Parameters.AddWithValue("text", Text);
        await command.ExecuteNonQueryAsync();
        fixture.Telemetry.Clear();
        using var response = await client.GetAsync($"{Posts}/{id}");
        Assert.Equal(HttpStatusCode.NotFound, response.StatusCode);
        Assert.DoesNotContain("PrivateMarker", await response.Content.ReadAsStringAsync());
        fixture.Telemetry.AssertOperations("posts.get", "rejected/not_found");
        fixture.Telemetry.AssertOperations("communities.summary", missingAuthor ? "success" : "rejected/not_found");
    }

    [Fact]
    public async Task ReadFailureDoesNotExposeTextOrReportAMissingPost()
    {
        using var owner = fixture.CreateClient();
        var authorId = await SignInAsync(owner);
        var communityId = await CreateCommunityAsync(owner, "Сбой чтения");
        using var created = await owner.PostAsJsonAsync(Posts, new { communityId, text = Text });
        var id = await ReadIdAsync(created);
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand("REVOKE SELECT ON communities.communities FROM imageboard_api", connection);
        await command.ExecuteNonQueryAsync();
        var signals = fixture.Telemetry;
        signals.Clear();
        try
        {
            using var read = await owner.GetAsync($"{Posts}/{id}");
            Assert.Equal(HttpStatusCode.InternalServerError, read.StatusCode);
            Assert.DoesNotContain("PrivateMarker", await read.Content.ReadAsStringAsync());
            using var choices = await owner.GetAsync(Choices);
            Assert.Equal(HttpStatusCode.InternalServerError, choices.StatusCode);
            using var list = await owner.GetAsync($"{Posts}/author/{authorId}");
            Assert.Equal(HttpStatusCode.InternalServerError, list.StatusCode);
            Assert.DoesNotContain("PrivateMarker", await list.Content.ReadAsStringAsync());
            signals.AssertOperations("posts.author", "incomplete");
            signals.AssertOperations("communities.summaries", "incomplete");
            signals.AssertOperations("posts.get", "incomplete");
            signals.AssertOperations("communities.summary", "incomplete");
            signals.AssertOperations("communities.publishable", "incomplete");
            using var personal = await owner.PostAsJsonAsync(Posts, new { communityId = (Guid?)null, text = Text });
            var personalId = await ReadIdAsync(personal);
            var personalPost = await owner.GetFromJsonAsync<JsonElement>($"{Posts}/{personalId}");
            Assert.Equal(Text, personalPost.GetProperty("text").GetString());
            var errors = signals.Logs.Where(log => log.Level == LogLevel.Error).ToArray();
            Assert.Equal(3, errors.Length);
            Assert.Equal(3, errors.Select(error => error.TraceId).Distinct().Count());
            signals.AssertNoLeaks("PrivateMarker", "permission denied", "Host=", "db.query.text");
        }
        finally
        {
            command.CommandText = "GRANT SELECT ON communities.communities TO imageboard_api";
            await command.ExecuteNonQueryAsync();
        }
    }

    [Theory]
    [InlineData("SELECT ON communities.memberships")]
    [InlineData("INSERT ON posts.posts")]
    [InlineData("INSERT ON posts.post_tags")]
    public async Task FailureCheckingRightsOrSavingDoesNotPublish(string privilege)
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var communityId = await CreateCommunityAsync(client, $"Сбой {privilege}");
        var before = await CountAsync();
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand($"REVOKE {privilege} FROM imageboard_api", connection);
        await command.ExecuteNonQueryAsync();
        var signals = fixture.Telemetry;
        signals.Clear();
        try
        {
            using var response = await client.PostAsJsonAsync(Posts, new { communityId, text = Text, tags = new[] { "TagMarker" } });
            Assert.Equal(HttpStatusCode.InternalServerError, response.StatusCode);
            signals.AssertOperations("posts.create", "incomplete");
            Assert.DoesNotContain(signals.Logs, log => log.Id.Id == 5001);
            Assert.Equal("RequestFailed", Assert.Single(signals.Logs, log => log.Level == LogLevel.Error).Id.Name);
            signals.AssertNoLeaks("PrivateMarker", "permission denied", "Host=", "db.query.text");
        }
        finally
        {
            command.CommandText = $"GRANT {privilege} TO imageboard_api";
            await command.ExecuteNonQueryAsync();
        }
        Assert.Equal(before, await CountAsync());
    }

    private sealed record AuthorItem(Guid Id, string Preview, DateTimeOffset PublishedAt, Choice? Community);
    private sealed record AuthorPage(AuthorItem[] Items, bool HasMore);

    private static async Task<AuthorPage> ReadPageAsync(HttpClient client, string path) =>
        Assert.IsType<AuthorPage>(await client.GetFromJsonAsync<AuthorPage>(path));

    private sealed record Choice(Guid Id, string Name);

    private static async Task<Guid> SignInAsync(HttpClient client)
    {
        var credentials = new { username = $"User_{Guid.NewGuid():N}"[..24], password = "Sparrows over snow 27" };
        using var registered = await client.PostAsJsonAsync("/api/identity/accounts", credentials);
        Assert.Equal(HttpStatusCode.Created, registered.StatusCode);
        using var signedIn = await client.PostAsJsonAsync("/api/identity/session", credentials);
        Assert.Equal(HttpStatusCode.OK, signedIn.StatusCode);
        return (await registered.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("userId").GetGuid();
    }

    private static async Task<Guid> CreateCommunityAsync(HttpClient client, string name)
    {
        using var response = await client.PostAsJsonAsync("/api/communities", new { name, rules = "Правила" });
        return await ReadIdAsync(response);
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

    private async Task<long> CountAsync()
    {
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand("SELECT count(*) FROM posts.posts", connection);
        return (long)(await command.ExecuteScalarAsync())!;
    }
}
