using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.Extensions.Logging;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed partial class CommentTests(IdentityPostgresFixture fixture) : IClassFixture<IdentityPostgresFixture>
{
    private const string Text = "PrivateCommentMarker\n<b>Обсуждение</b>";

    [Fact]
    public async Task ReaderCommentsAndRepliesOnCommunityPostAndGuestReadsPersistedDiscussion()
    {
        using var owner = fixture.CreateClient();
        using var reader = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        var author = await SignInAsync(owner);
        var visitor = await SignInAsync(reader);
        var community = await CreateAsync(owner, "/api/communities", new { name = "Клуб читателей", rules = "Правила" });
        var path = PathFor(await CreatePostAsync(owner, community));
        Assert.Empty(await ReadAsync(guest, path));
        var signals = fixture.Telemetry;
        signals.Clear();

        var root = await CreateAsync(reader, path, new { text = $" {Text} " });
        using var anonymousReply = await guest.PostAsJsonAsync(path, new { text = "Ответ гостя", parentId = root });
        Assert.Equal(HttpStatusCode.Unauthorized, anonymousReply.StatusCode);
        var reply = await CreateAsync(reader, path, new { text = "Вдогонку", parentId = root });
        var nested = await CreateAsync(owner, path, new { text = "Спасибо", parentId = reply });
        using var renamed = await reader.PutAsJsonAsync($"/api/users/{visitor.UserId}/profile",
            new { displayName = "Имя после публикации", bio = "" });
        Assert.Equal(HttpStatusCode.OK, renamed.StatusCode);
        visitor = visitor with { DisplayName = "Имя после публикации" };
        var items = await ReadAsync(guest, path);
        Assert.Equal([root, reply, nested], items.Select(item => item.Id));
        Assert.Equal(new Item(root, null, Text, items[0].CreatedAt, visitor), items[0]);
        Assert.Equal(new Item(reply, root, "Вдогонку", items[1].CreatedAt, visitor), items[1]);
        Assert.Equal(new Item(nested, reply, "Спасибо", items[2].CreatedAt, author), items[2]);
        Assert.All(items, item => Assert.Equal(TimeSpan.Zero, item.CreatedAt.Offset));
        Assert.Equal(items, await ReadAsync(reader, path));

        signals.AssertOperations("comments.create", "success", "success", "success");
        signals.AssertOperations("comments.list", "success", "success");
        signals.AssertOperations("users.profile.display_names", "success", "success", "success", "success", "success");
        Assert.Equal(3, signals.Logs.Count(log => log.Id is { Id: 7001, Name: "CommentCreated" }));
        signals.AssertNoLeaks("PrivateCommentMarker", visitor.DisplayName, visitor.UserId.ToString(), "db.query.text");
    }

    [Fact]
    public async Task CreatedRepresentationsMatchThePersistedRootAndReply()
    {
        using var client = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        var author = await SignInAsync(client);
        var postId = await CreatePostAsync(client);
        var path = PathFor(postId);
        var root = await SubmitAsync(null);
        var reply = await SubmitAsync(root.Id);
        Assert.Equal([root, reply], await ReadAsync(client, path));

        async Task<Item> SubmitAsync(Guid? parentId)
        {
            using var response = await client.PostAsJsonAsync(path, new { text = $" {Text} ", parentId });
            Assert.Equal(HttpStatusCode.Created, response.StatusCode);
            Assert.True(response.Headers.CacheControl?.NoStore);
            var item = Assert.IsType<Item>(await response.Content.ReadFromJsonAsync<Item>());
            Assert.Equal(7, item.Id.Version);
            Assert.Equal(item.CreatedAt.ToUnixTimeMilliseconds(), Convert.ToInt64(item.Id.ToString("N")[..12], 16));
            Assert.Equal($"{path}/{item.Id}", response.Headers.Location?.OriginalString);
            using var fetched = await guest.GetAsync(response.Headers.Location);
            Assert.Equal(HttpStatusCode.OK, fetched.StatusCode);
            Assert.True(fetched.Headers.CacheControl?.NoStore);
            Assert.Equal(item, await fetched.Content.ReadFromJsonAsync<Item>());
            Assert.Equal(new Item(item.Id, parentId, Text, item.CreatedAt, author), item);
            Assert.Equal(TimeSpan.Zero, item.CreatedAt.Offset);
            return item;
        }
    }

    [Fact]
    public async Task CommentAddressRequiresBothTheCorrectPostAndAnExistingComment()
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var first = PathFor(await CreatePostAsync(client));
        var second = PathFor(await CreatePostAsync(client));
        var id = await CreateAsync(client, first, new { text = Text });
        var signals = fixture.Telemetry;
        signals.Clear();
        foreach (var address in new[] { $"{second}/{id}", $"{first}/{Guid.NewGuid()}" })
        {
            using var response = await client.GetAsync(address);
            Assert.Equal(HttpStatusCode.NotFound, response.StatusCode);
            Assert.DoesNotContain("PrivateCommentMarker", await response.Content.ReadAsStringAsync());
        }
        using var found = await client.GetAsync($"{first}/{id}");
        Assert.Equal(HttpStatusCode.OK, found.StatusCode);
        signals.AssertOperations("comments.get", "rejected/not_found", "rejected/not_found", "success");
        signals.AssertNoLeaks("PrivateCommentMarker", id.ToString(), "db.query.text");
    }

    [Fact]
    public async Task MissingCommentAuthorKeepsTheReplyContextAndEqualTimesUseIdOrder()
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var id = await CreatePostAsync(client);
        var path = PathFor(id);
        var parent = await CreateAsync(client, path, new { text = Text });
        var reply = await CreateAsync(client, path, new { text = "Ответ", parentId = parent });
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand("""
            UPDATE comments.comments
            SET created_at = '2026-01-01T00:00:00Z',
                author_id = CASE WHEN id = @parent THEN gen_random_uuid() ELSE author_id END
            WHERE post_id = @id
            """, connection);
        command.Parameters.AddWithValue("parent", parent);
        command.Parameters.AddWithValue("id", id);
        Assert.Equal(2, await command.ExecuteNonQueryAsync());
        var items = await ReadAsync(client, path);
        Assert.Equal(new[] { parent, reply }.Order(), items.Select(item => item.Id));
        Assert.Equal("Автор недоступен", items.Single(item => item.Id == parent).Author.DisplayName);
        Assert.Equal(parent, items.Single(item => item.Id == reply).ParentId);
    }

    [Fact]
    public async Task MissingAndCrossPostParentsAreRejectedWithoutWritingToEitherPost()
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var first = PathFor(await CreatePostAsync(client));
        var second = PathFor(await CreatePostAsync(client));
        var parent = await CreateAsync(client, first, new { text = Text, parentId = (Guid?)null });
        var signals = fixture.Telemetry;
        signals.Clear();
        foreach (var parentId in new[] { parent, Guid.NewGuid() })
        {
            using var refused = await client.PostAsJsonAsync(second, new { text = Text, parentId });
            Assert.Equal(HttpStatusCode.NotFound, refused.StatusCode);
            Assert.DoesNotContain("PrivateCommentMarker", await refused.Content.ReadAsStringAsync());
        }

        Assert.Equal(parent, Assert.Single(await ReadAsync(client, first)).Id);
        Assert.Empty(await ReadAsync(client, second));
        signals.AssertOperations("comments.create", "rejected/parent_not_found", "rejected/parent_not_found");
        Assert.Equal(2, signals.Logs.Count(log => log.Id is { Id: 7002, Name: "CommentRejected" }
            && Equals(log.Fields["Reason"], "parent_not_found")));
        signals.AssertNoLeaks("PrivateCommentMarker", parent.ToString());
    }

    [Fact]
    public async Task HiddenAndMissingPostsBlockReadsCommentsAndRepliesEvenForPostAuthor()
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var id = await CreatePostAsync(client);
        var path = PathFor(id);
        var root = await CreateAsync(client, path, new { text = Text });
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand("UPDATE posts.posts SET is_hidden = true WHERE id = @id", connection);
        command.Parameters.AddWithValue("id", id);
        Assert.Equal(1, await command.ExecuteNonQueryAsync());
        var missing = Guid.NewGuid();
        foreach (var target in new[] { path, PathFor(missing) })
        {
            fixture.Telemetry.Clear();
            using var get = await client.GetAsync(target);
            Assert.Equal(HttpStatusCode.NotFound, get.StatusCode);
            Assert.DoesNotContain("PrivateCommentMarker", await get.Content.ReadAsStringAsync());
            using var single = await client.GetAsync($"{target}/{root}");
            Assert.Equal(HttpStatusCode.NotFound, single.StatusCode);
            Assert.DoesNotContain("PrivateCommentMarker", await single.Content.ReadAsStringAsync());
            using var reply = await client.PostAsJsonAsync(target, new { text = Text, parentId = root });
            using var comment = await client.PostAsJsonAsync(target, new { text = Text });
            Assert.Equal(HttpStatusCode.NotFound, reply.StatusCode);
            Assert.Equal(HttpStatusCode.NotFound, comment.StatusCode);
            fixture.Telemetry.AssertOperations("comments.create", "rejected/post_unavailable", "rejected/post_unavailable");
            fixture.Telemetry.AssertOperations("comments.list", "rejected/post_unavailable");
            fixture.Telemetry.AssertOperations("comments.get", "rejected/post_unavailable");
            fixture.Telemetry.AssertNoLeaks("PrivateCommentMarker");
        }
        command.CommandText = "SELECT count(*) FROM comments.comments WHERE post_id IN (@id, @missing)";
        command.Parameters.AddWithValue("missing", missing);
        Assert.Equal(1L, await command.ExecuteScalarAsync());
    }

    [Fact]
    public async Task DraftOwnerMustMatchTheAuthenticatedAccountBeforeWriting()
    {
        using var first = fixture.CreateClient();
        using var second = fixture.CreateClient();
        var owner = await SignInAsync(first);
        var reader = await SignInAsync(second);
        var path = PathFor(await CreatePostAsync(first));
        var parent = await CreateAsync(first, path, new { text = "Исходная реплика" });
        var signals = fixture.Telemetry;
        signals.Clear();

        const string header = "X-Expected-User-Id";
        second.DefaultRequestHeaders.Add(header, owner.UserId.ToString());
        using var refused = await second.PostAsJsonAsync(path, new { text = Text, parentId = parent });
        Assert.Equal(HttpStatusCode.Conflict, refused.StatusCode);
        Assert.Equal("application/problem+json", refused.Content.Headers.ContentType?.MediaType);
        Assert.Equal(parent, Assert.Single(await ReadAsync(first, path)).Id);
        signals.AssertOperations("comments.create", "rejected/account_changed");
        var rejection = Assert.Single(signals.Logs, log => log.Id is { Id: 7002, Name: "CommentRejected" });
        Assert.Equal("account_changed", rejection.Fields["Reason"]);
        Assert.DoesNotContain(signals.Logs, log => log.Id.Id == 7001);
        signals.AssertNoLeaks("PrivateCommentMarker", owner.UserId.ToString(), reader.UserId.ToString());

        second.DefaultRequestHeaders.Remove(header);
        second.DefaultRequestHeaders.Add(header, "not-a-uuid");
        using var invalid = await second.PostAsJsonAsync(path, new { text = Text });
        Assert.Equal(HttpStatusCode.BadRequest, invalid.StatusCode);
        Assert.Single(await ReadAsync(first, path));

        second.DefaultRequestHeaders.Remove(header);
        second.DefaultRequestHeaders.Add(header, reader.UserId.ToString());
        var id = await CreateAsync(second, path, new { text = Text, parentId = parent });
        Assert.Equal(reader, Assert.Single(await ReadAsync(first, path), item => item.Id == id).Author);
        signals.AssertOperations("comments.create", "rejected/account_changed", "success");
    }

    [Fact]
    public async Task DepthLimitAllowsLastLevelButNeverInsertsBeyondIt()
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var path = PathFor(await CreatePostAsync(client));
        Guid? parent = null;
        for (var depth = 0; depth <= 100; depth++)
        {
            using var response = await client.PostAsJsonAsync(path, new { text = Text, parentId = parent });
            Assert.Equal(HttpStatusCode.Created, response.StatusCode);
            var entry = Assert.IsType<Entry>(await response.Content.ReadFromJsonAsync<Entry>());
            Assert.Equal(depth, entry.Depth);
            Assert.Equal(depth < 100, entry.CanReply);
            Assert.Equal(parent, entry.ParentId);
            parent = entry.Id;
        }
        fixture.Telemetry.Clear();
        using var rejected = await client.PostAsJsonAsync(path, new { text = Text, parentId = parent });
        Assert.Equal(HttpStatusCode.BadRequest, rejected.StatusCode);
        var problem = await rejected.Content.ReadFromJsonAsync<JsonElement>();
        Assert.True(problem.GetProperty("errors").TryGetProperty("parentId", out _));
        fixture.Telemetry.AssertOperations("comments.create", "rejected/depth_limit");
        Assert.Equal(101, (await ReadAsync(client, path)).Length);
        Assert.Empty((await ReadPageAsync(client, $"{path}/page?parentId={parent}")).Items);
    }

    [Fact]
    public async Task GuestForgedAuthorAndInvalidInputCannotWrite()
    {
        using var owner = fixture.CreateClient();
        using var client = fixture.CreateClient();
        var author = await SignInAsync(owner);
        var path = PathFor(await CreatePostAsync(owner));
        using var anonymous = await client.PostAsJsonAsync(path, new { text = Text });
        Assert.Equal(HttpStatusCode.Unauthorized, anonymous.StatusCode);

        var reader = await SignInAsync(client);
        fixture.Telemetry.Clear();
        foreach (var invalid in new object[]
        {
            new { text = Text, authorId = author.UserId }, new { text = Text, userId = author.UserId },
            new { text = Text, parentId = "bad-id" }, new { }, new { text = "" }, new { text = " \t\u200B" },
            new { text = "a\0b" }, new { text = "a\uFFFE" }, new { text = new string('a', 1999) + "📖" }
        })
        {
            using var response = await client.PostAsJsonAsync(path, invalid);
            Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
        }
        Assert.Empty(await ReadAsync(owner, path));
        fixture.Telemetry.AssertOperations("comments.create");
        foreach (var length in new[] { 1, 1999, 2000 })
        {
            var text = new string('a', length);
            var id = await CreateAsync(client, path, new { text });
            var item = Assert.Single(await ReadAsync(owner, path), row => row.Id == id);
            Assert.Equal(reader, item.Author);
            Assert.Equal(text, item.Text);
        }
        fixture.Telemetry.AssertNoLeaks("PrivateCommentMarker", author.UserId.ToString());
    }

    [Theory]
    [InlineData("SELECT ON posts.posts")]
    [InlineData("SELECT ON users.profiles")]
    [InlineData("INSERT ON comments.comments")]
    [InlineData("SELECT ON comments.comments")]
    public async Task StorageFailuresDoNotMasqueradeAsRejectionOrEmptyDiscussion(string privilege)
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var path = PathFor(await CreatePostAsync(client));
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand($"REVOKE {privilege} FROM imageboard_api", connection);
        await command.ExecuteNonQueryAsync();
        var signals = fixture.Telemetry;
        signals.Clear();
        try
        {
            var reading = privilege == "SELECT ON comments.comments";
            using var result = reading ? await client.GetAsync(path) : await client.PostAsJsonAsync(path, new { text = Text });
            Assert.Equal(HttpStatusCode.InternalServerError, result.StatusCode);
            signals.AssertOperations(reading ? "comments.list" : "comments.create", "incomplete");
            Assert.DoesNotContain(signals.Logs, log => log.Id.Id is 7001 or 7002);
            Assert.Equal("RequestFailed", Assert.Single(signals.Logs, log => log.Level == LogLevel.Error).Id.Name);
            signals.AssertNoLeaks("PrivateCommentMarker", "permission denied", "Host=", "db.query.text");
            if (reading)
            {
                signals.Clear();
                using var single = await client.GetAsync($"{path}/{Guid.NewGuid()}");
                Assert.Equal(HttpStatusCode.InternalServerError, single.StatusCode);
                signals.AssertOperations("comments.get", "incomplete");
                Assert.Equal("RequestFailed", Assert.Single(signals.Logs, log => log.Level == LogLevel.Error).Id.Name);
                signals.AssertNoLeaks("permission denied", "Host=", "db.query.text");

                signals.Clear();
                using var page = await client.GetAsync(path + "/page");
                Assert.Equal(HttpStatusCode.InternalServerError, page.StatusCode);
                signals.AssertOperations("comments.page", "incomplete");
                signals.Clear();
                using var context = await client.GetAsync($"{path}/context?commentId={Guid.NewGuid()}");
                Assert.Equal(HttpStatusCode.InternalServerError, context.StatusCode);
                signals.AssertOperations("comments.context", "incomplete");
                signals.AssertNoLeaks("permission denied", "Host=", "db.query.text");
            }
        }
        finally
        {
            command.CommandText = $"GRANT {privilege} TO imageboard_api";
            await command.ExecuteNonQueryAsync();
        }
        Assert.Empty(await ReadAsync(client, path));
    }

    private sealed record Author(Guid UserId, string DisplayName);
    private sealed record Item(Guid Id, Guid? ParentId, string Text, DateTimeOffset CreatedAt, Author Author);

    private static string PathFor(Guid id) => $"/api/posts/{id}/comments";

    private static async Task<Author> SignInAsync(HttpClient client)
    {
        var credentials = new { username = $"User_{Guid.NewGuid():N}"[..24], password = "Sparrows over snow 27" };
        using var registered = await client.PostAsJsonAsync("/api/identity/accounts", credentials);
        Assert.Equal(HttpStatusCode.Created, registered.StatusCode);
        using var signedIn = await client.PostAsJsonAsync("/api/identity/session", credentials);
        Assert.Equal(HttpStatusCode.OK, signedIn.StatusCode);
        return new((await registered.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("userId").GetGuid(),
            credentials.username);
    }

    private static Task<Guid> CreatePostAsync(HttpClient client, Guid? communityId = null) =>
        CreateAsync(client, "/api/posts", new { communityId, text = "Пост для обсуждения" });

    private static async Task<Guid> CreateAsync(HttpClient client, string path, object payload)
    {
        using var response = await client.PostAsJsonAsync(path, payload);
        Assert.Equal(HttpStatusCode.Created, response.StatusCode);
        var body = await response.Content.ReadFromJsonAsync<JsonElement>();
        if (path.EndsWith("/comments", StringComparison.Ordinal))
        {
            Assert.Equal(["author", "canReply", "createdAt", "depth", "hasReplies", "id", "parentId", "status", "text"],
                body.EnumerateObject().Select(field => field.Name).Order(StringComparer.Ordinal));
        }
        else
        {
            Assert.Equal("id", Assert.Single(body.EnumerateObject()).Name);
        }
        var id = body.GetProperty("id").GetGuid();
        Assert.NotEqual(Guid.Empty, id);
        return id;
    }

    private static async Task<Item[]> ReadAsync(HttpClient client, string path)
    {
        using var response = await client.GetAsync(path);
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.True(response.Headers.CacheControl?.NoStore);
        return Assert.IsType<Item[]>(await response.Content.ReadFromJsonAsync<Item[]>());
    }
}
