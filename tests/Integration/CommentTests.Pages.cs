using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

public sealed partial class CommentTests
{
    private sealed record Entry(Guid Id, Guid? ParentId, string Text, DateTimeOffset CreatedAt, Author Author,
        int Depth, string Status, bool HasReplies, bool CanReply);

    private sealed record Page(Entry[] Items, string? NextCursor);

    [Fact]
    public async Task PagesAreScopedToOnePostAndParentEvenWithMixedIdsAtTheSameTime()
    {
        using var client = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        await SignInAsync(client);
        var post = await CreatePostAsync(client);
        var path = PathFor(post);
        var other = PathFor(await CreatePostAsync(client));
        var root = await CreateAsync(client, path, new { text = Text });
        var second = await CreateAsync(client, path, new { text = "Второй" });
        var reply = await CreateAsync(client, path, new { text = "Ответ", parentId = root });
        var nested = await CreateAsync(client, path, new { text = "Глубже", parentId = reply });
        var sibling = await CreateAsync(client, path, new { text = "Ещё", parentId = root });
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        var legacy = Guid.NewGuid();
        await using var command = new NpgsqlCommand("""
            UPDATE comments.comments SET created_at = '2026-01-01 01:02:03.123456Z' WHERE post_id = @post;
            INSERT INTO comments.comments(id, post_id, author_id, text, created_at, depth, status)
            SELECT @legacy, post_id, author_id, 'Старая реплика', created_at, 0, 0
            FROM comments.comments WHERE id = @root
            """, db);
        command.Parameters.AddWithValue("post", post);
        command.Parameters.AddWithValue("root", root);
        command.Parameters.AddWithValue("legacy", legacy);
        await command.ExecuteNonQueryAsync();

        fixture.Telemetry.Clear();
        var first = await ReadPageAsync(guest, path + "/page?limit=2");
        Assert.Equal(2, first.Items.Length);
        Assert.NotEmpty(first.NextCursor!);
        var last = await ReadPageAsync(guest, path + "/page?limit=2&cursor=" + first.NextCursor);
        Assert.Null(last.NextCursor);
        var roots = first.Items.Concat(last.Items).ToArray();
        Assert.Equal(new[] { root, second, legacy }.Order(), roots.Select(row => row.Id));
        Assert.All(roots, row => { Assert.Null(row.ParentId); Assert.Equal(0, row.Depth); });
        Assert.Equal(root, Assert.Single(roots, row => row.HasReplies).Id);
        Assert.Equal(7, second.Version);
        Assert.Equal(4, legacy.Version);

        var url = $"{path}/page?parentId={root}&limit=1";
        var a = await ReadPageAsync(guest, url);
        var b = await ReadPageAsync(guest, url + "&cursor=" + a.NextCursor);
        Assert.Null(b.NextCursor);
        var replies = new[] { Assert.Single(a.Items), Assert.Single(b.Items) };
        Assert.Equal(new[] { reply, sibling }.Order(), replies.Select(row => row.Id));
        Assert.All(replies, row =>
        {
            Assert.Equal(root, row.ParentId);
            Assert.Equal(1, row.Depth);
            Assert.Equal("Active", row.Status);
            Assert.True(row.CanReply);
        });
        Assert.Equal(reply, Assert.Single(replies, row => row.HasReplies).Id);
        var deep = Assert.Single((await ReadPageAsync(guest, $"{path}/page?parentId={reply}")).Items);
        Assert.Equal(nested, deep.Id);
        Assert.Equal(2, deep.Depth);
        Assert.Empty((await ReadPageAsync(guest, $"{path}/page?parentId={nested}")).Items);
        fixture.Telemetry.AssertOperations("comments.page", Enumerable.Repeat("success", 6).ToArray());
        fixture.Telemetry.AssertOperations("users.profile.display_names", Enumerable.Repeat("success", 5).ToArray());
        fixture.Telemetry.AssertNoLeaks("PrivateCommentMarker", root.ToString(), first.NextCursor!, "db.query.text");

        fixture.Telemetry.Clear();
        foreach (var target in new[] { path + "/page?cursor=bad", url + "&cursor=" + first.NextCursor,
            other + "/page?cursor=" + first.NextCursor, path + "/page?cursor=" + a.NextCursor })
        {
            using var invalid = await guest.GetAsync(target);
            Assert.Equal(HttpStatusCode.BadRequest, invalid.StatusCode);
        }
        foreach (var limit in new[] { 0, -1, 51 })
        {
            using var invalid = await guest.GetAsync($"{path}/page?limit={limit}");
            Assert.Equal(HttpStatusCode.BadRequest, invalid.StatusCode);
        }
        foreach (var query in new[] { "parentId=", "parentId=bad", $"parentId={root}&parentId={root}" })
        {
            using var invalid = await guest.GetAsync($"{path}/page?{query}");
            Assert.Equal(HttpStatusCode.BadRequest, invalid.StatusCode);
        }
        using var wrong = await guest.GetAsync($"{other}/page?parentId={root}");
        using var missing = await guest.GetAsync(PathFor(Guid.NewGuid()) + "/page");
        Assert.Equal(HttpStatusCode.NotFound, wrong.StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, missing.StatusCode);
        fixture.Telemetry.AssertOperations("comments.page", "rejected/invalid_cursor", "rejected/invalid_cursor",
            "rejected/invalid_cursor", "rejected/invalid_cursor", "rejected/invalid_limit", "rejected/invalid_limit",
            "rejected/invalid_limit", "rejected/parent_not_found", "rejected/post_unavailable");
    }

    [Fact]
    public async Task ContextReturnsOnlyTheRequestedChainForAVisiblePost()
    {
        using var client = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        var author = await SignInAsync(client);
        var path = PathFor(await CreatePostAsync(client));
        var other = PathFor(await CreatePostAsync(client));
        var root = await CreateAsync(client, path, new { text = Text });
        var reply = await CreateAsync(client, path, new { text = "Ответ", parentId = root });
        await CreateAsync(client, path, new { text = "Сосед", parentId = root });
        client.DefaultRequestHeaders.Add("X-Expected-User-Id", author.UserId.ToString());
        Assert.Equal(HttpStatusCode.NoContent, (await client.DeleteAsync($"{path}/{root}")).StatusCode);

        fixture.Telemetry.Clear();
        var url = $"{path}/context?commentId={reply}";
        using var response = await guest.GetAsync(url);
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.True(response.Headers.CacheControl?.NoStore);
        var chain = Assert.IsType<Entry[]>(await response.Content.ReadFromJsonAsync<Entry[]>());
        Assert.Equal([reply, root], chain.Select(i => i.Id));
        Assert.False(chain[0].HasReplies);
        Assert.True(chain[1].HasReplies);
        Assert.Equal("DeletedByAuthor", chain[1].Status);
        Assert.Equal("Комментарий удалён пользователем", chain[1].Text);
        Assert.DoesNotContain("PrivateCommentMarker", await response.Content.ReadAsStringAsync());
        foreach (var target in new[] { $"{other}/context?commentId={reply}",
            $"{PathFor(Guid.NewGuid())}/context?commentId={reply}" })
            Assert.Equal(HttpStatusCode.NotFound, (await guest.GetAsync(target)).StatusCode);
        foreach (var query in new[] { "", "?commentId=bad", $"?commentId={root}&commentId={reply}" })
            Assert.Equal(HttpStatusCode.BadRequest, (await guest.GetAsync(path + "/context" + query)).StatusCode);
        fixture.Telemetry.AssertOperations("comments.context", "success", "rejected/not_found", "rejected/post_unavailable");
        fixture.Telemetry.AssertOperations("identity.usernames", "success");
        fixture.Telemetry.AssertNoLeaks("PrivateCommentMarker", root.ToString(), "db.query.text");
    }

    [Fact]
    public async Task LegacyDepthBeyondSmallintIsReadableButDoesNotAllowAnotherReply()
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var path = PathFor(await CreatePostAsync(client));
        var parent = await CreateAsync(client, path, new { text = Text });
        var reply = await CreateAsync(client, path, new { text = "Старый ответ", parentId = parent });
        // Последнее звено длинной цепочки. Перенос всей цепочки проверяют IdentityMigrationTests.
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var update = new NpgsqlCommand("""
            UPDATE comments.comments SET depth = 32767, legacy_depth = 32768 WHERE id = @reply
            """, db);
        update.Parameters.AddWithValue("reply", reply);
        Assert.Equal(1, await update.ExecuteNonQueryAsync());
        var entry = Assert.Single((await ReadPageAsync(client, $"{path}/page?parentId={parent}")).Items);
        Assert.Equal(32768, entry.Depth);
        Assert.False(entry.CanReply);
        Assert.Equal(entry, await client.GetFromJsonAsync<Entry>($"{path}/{reply}"));
        using var blocked = await client.PostAsJsonAsync(path, new { text = Text, parentId = reply });
        Assert.Equal(HttpStatusCode.BadRequest, blocked.StatusCode);
        Assert.Empty((await ReadPageAsync(client, $"{path}/page?parentId={reply}")).Items);
    }

    private static async Task<Page> ReadPageAsync(HttpClient client, string path)
    {
        using var response = await client.GetAsync(path);
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.True(response.Headers.CacheControl?.NoStore);
        return Assert.IsType<Page>(await response.Content.ReadFromJsonAsync<Page>());
    }
}
