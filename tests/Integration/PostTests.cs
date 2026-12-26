using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.Extensions.Logging;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed class PostTests(IdentityPostgresFixture fixture) : IClassFixture<IdentityPostgresFixture>
{
    private const string Posts = "/api/posts";
    private const string Choices = "/api/communities/publishable";
    private const string Text = "PrivateMarker\n<b>Обсуждение</b>";

    [Fact]
    public async Task PersonalPostNeedsOnlySessionAndIsVisibleOnProfileAndByLinkUntilHidden()
    {
        using var owner = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        var authorId = await SignInAsync(owner);
        var list = $"{Posts}/personal/{authorId}";
        var payload = new { communityId = (Guid?)null, text = Text, authorId = Guid.NewGuid(), isHidden = true };
        using var anonymous = await guest.PostAsJsonAsync(Posts, payload);
        Assert.Equal(HttpStatusCode.Unauthorized, anonymous.StatusCode);
        Assert.Empty(Assert.IsType<JsonElement[]>(await guest.GetFromJsonAsync<JsonElement[]>(list)));

        var signals = fixture.Telemetry;
        signals.Clear();
        using var created = await owner.PostAsJsonAsync(Posts, payload);
        var id = await ReadIdAsync(created);
        Assert.Equal($"{Posts}/{id}", created.Headers.Location?.AbsolutePath);
        var post = await guest.GetFromJsonAsync<JsonElement>(created.Headers.Location);
        Assert.Equal(id, post.GetProperty("id").GetGuid());
        Assert.Equal(authorId, post.GetProperty("author").GetProperty("userId").GetGuid());
        Assert.Equal(Text, post.GetProperty("text").GetString());
        Assert.Equal(JsonValueKind.Null, post.GetProperty("community").ValueKind);
        using var profile = await guest.GetAsync(list);
        Assert.True(profile.Headers.CacheControl?.NoStore);
        var preview = Assert.Single(Assert.IsType<JsonElement[]>(await profile.Content.ReadFromJsonAsync<JsonElement[]>()));
        Assert.Equal(id, preview.GetProperty("id").GetGuid());
        Assert.Equal(Text, preview.GetProperty("preview").GetString());
        Assert.Equal(post.GetProperty("publishedAt").GetDateTimeOffset(), preview.GetProperty("publishedAt").GetDateTimeOffset());

        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var hide = new NpgsqlCommand("UPDATE posts.posts SET is_hidden = true WHERE id = @id AND community_id IS NULL", connection);
        hide.Parameters.AddWithValue("id", id);
        Assert.Equal(1, await hide.ExecuteNonQueryAsync());
        Assert.Empty(Assert.IsType<JsonElement[]>(await owner.GetFromJsonAsync<JsonElement[]>(list)));
        using var denied = await guest.GetAsync(created.Headers.Location);
        Assert.Equal(HttpStatusCode.NotFound, denied.StatusCode);
        signals.AssertOperations("posts.create", "success");
        signals.AssertOperations("posts.get", "success", "rejected/not_found");
        signals.AssertOperations("posts.personal", "success", "success");
        signals.AssertOperations("communities.can_publish");
        signals.AssertOperations("communities.summary");
        signals.AssertNoLeaks("PrivateMarker", "db.query.text");
    }

    [Fact]
    public async Task FailedPersonalListReturnsAnErrorInsteadOfAnEmptyProfile()
    {
        using var owner = fixture.CreateClient();
        var authorId = await SignInAsync(owner);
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
            using var result = await owner.GetAsync($"{Posts}/personal/{authorId}");
            Assert.Equal(HttpStatusCode.InternalServerError, result.StatusCode);
            Assert.DoesNotContain("PrivateMarker", await result.Content.ReadAsStringAsync());
            signals.AssertOperations("posts.personal", "incomplete");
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
    public async Task PersonalListFiltersBeforeLimitingAndBreaksTiesById()
    {
        using var author = fixture.CreateClient();
        var authorId = await SignInAsync(author);
        var list = $"{Posts}/personal/{authorId}";
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var insert = new NpgsqlCommand("""
            INSERT INTO posts.posts (id, author_id, community_id, text, published_at, is_hidden)
            SELECT lpad(n::text, 32, '0')::uuid,
                CASE WHEN n = 14 THEN gen_random_uuid() ELSE @author END,
                CASE WHEN n = 13 THEN gen_random_uuid() END,
                n::text || repeat('я', 180), now(), n = 12
            FROM generate_series(1, 14) n
            """, connection);
        insert.Parameters.AddWithValue("author", authorId);
        await insert.ExecuteNonQueryAsync();
        fixture.Telemetry.Clear();
        var result = await author.GetFromJsonAsync<JsonElement[]>(list);
        Assert.Equal(Enumerable.Range(2, 10).Reverse().Select(n => n.ToString().PadRight(160, 'я')),
            result!.Select(item => item.GetProperty("preview").GetString()));
        using var missing = await author.GetAsync($"{Posts}/personal/{Guid.NewGuid()}");
        Assert.Equal(HttpStatusCode.NotFound, missing.StatusCode);
        fixture.Telemetry.AssertOperations("posts.personal", "success", "rejected/not_found");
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
        Assert.Equal(5, post.EnumerateObject().Count());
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
        await SignInAsync(owner);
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
            signals.AssertOperations("posts.get", "incomplete");
            signals.AssertOperations("communities.summary", "incomplete");
            signals.AssertOperations("communities.publishable", "incomplete");
            using var personal = await owner.PostAsJsonAsync(Posts, new { communityId = (Guid?)null, text = Text });
            var personalId = await ReadIdAsync(personal);
            var personalPost = await owner.GetFromJsonAsync<JsonElement>($"{Posts}/{personalId}");
            Assert.Equal(Text, personalPost.GetProperty("text").GetString());
            var errors = signals.Logs.Where(log => log.Level == LogLevel.Error).ToArray();
            Assert.Equal(2, errors.Length);
            Assert.Equal(2, errors.Select(error => error.TraceId).Distinct().Count());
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
            using var response = await client.PostAsJsonAsync(Posts, new { communityId, text = Text });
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
