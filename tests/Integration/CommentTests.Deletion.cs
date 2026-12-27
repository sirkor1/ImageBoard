using System.Net;
using System.Net.Http.Json;
using ImageBoard.Modules.Comments.Contracts;
using Microsoft.Extensions.DependencyInjection;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

public sealed partial class CommentTests
{
    [Theory]
    [InlineData(false, "DeletedByAuthor", "Комментарий удалён пользователем")]
    [InlineData(true, "DeletedByModerator", "Комментарий удалён модератором")]
    public async Task RemovalErasesStoredTextAndPreservesReplies(bool moderated, string status, string replacement)
    {
        using var client = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        var author = await SignInAsync(client);
        var post = await CreatePostAsync(client);
        var path = PathFor(post);
        var root = await CreateAsync(client, path, new { text = Text });
        var child = await CreateAsync(client, path, new { text = replacement, parentId = root });
        client.DefaultRequestHeaders.Add("X-Expected-User-Id", author.UserId.ToString());
        var signals = fixture.Telemetry;
        signals.Clear();
        for (var attempt = 0; attempt < 2; attempt++)
        {
            if (moderated)
            {
                using var scope = fixture.Services.CreateScope();
                var moderation = scope.ServiceProvider.GetRequiredService<ICommentModeration>();
                Assert.True(await moderation.DeleteByModeratorAsync(post, root, default));
            }
            else
            {
                using var response = await client.DeleteAsync($"{path}/{root}");
                Assert.Equal(HttpStatusCode.NoContent, response.StatusCode);
            }
        }
        signals.AssertOperations(moderated ? "comments.moderate" : "comments.delete", "success", "success");
        // Другое решение не перезаписывает первоначальную причину.
        if (moderated)
            Assert.Equal(HttpStatusCode.NoContent, (await client.DeleteAsync($"{path}/{root}")).StatusCode);
        else
        {
            using var scope = fixture.Services.CreateScope();
            Assert.True(await scope.ServiceProvider.GetRequiredService<ICommentModeration>()
                .DeleteByModeratorAsync(post, root, default));
        }
        Assert.Single(signals.Logs, log => log.Id.Id == 7003);

        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var query = new NpgsqlCommand("SELECT text FROM comments.comments WHERE id = @root", db);
        query.Parameters.AddWithValue("root", root);
        Assert.Equal(replacement, await query.ExecuteScalarAsync());
        var parent = Assert.Single((await ReadPageAsync(guest, path + "/page")).Items);
        Assert.Equal(root, parent.Id);
        Assert.Equal(status, parent.Status);
        Assert.True(parent.HasReplies);
        Assert.Equal(replacement, parent.Text);
        Assert.Equal(parent, await guest.GetFromJsonAsync<Entry>($"{path}/{root}"));
        var reply = Assert.Single((await ReadPageAsync(guest, $"{path}/page?parentId={root}")).Items);
        Assert.Equal(child, reply.Id);
        Assert.Equal(root, reply.ParentId);
        Assert.Equal("Active", reply.Status);
        Assert.Equal(replacement, reply.Text);
        Assert.Equal([parent, reply], Assert.IsType<Entry[]>(await guest.GetFromJsonAsync<Entry[]>(path)));
        signals.AssertNoLeaks("PrivateCommentMarker", author.UserId.ToString(), root.ToString(), "db.query.text");
    }

    [Fact]
    public async Task DeletionIsBoundToCurrentAuthorPostAndSession()
    {
        using var client = fixture.CreateClient();
        using var reader = fixture.CreateClient();
        var author = await SignInAsync(client);
        var path = PathFor(await CreatePostAsync(client));
        var other = PathFor(await CreatePostAsync(client));
        var id = await CreateAsync(client, path, new { text = Text });
        var address = $"{path}/{id}";
        Assert.Equal(HttpStatusCode.Unauthorized, (await reader.DeleteAsync(address)).StatusCode);
        var stranger = await SignInAsync(reader);
        reader.DefaultRequestHeaders.Add("X-Expected-User-Id", stranger.UserId.ToString());
        Assert.Equal(HttpStatusCode.BadRequest, (await client.DeleteAsync(address)).StatusCode);
        fixture.Telemetry.Clear();
        Assert.Equal(HttpStatusCode.NotFound, (await reader.DeleteAsync(address)).StatusCode);
        using var changed = new HttpRequestMessage(HttpMethod.Delete, address);
        changed.Headers.Add("X-Expected-User-Id", stranger.UserId.ToString());
        Assert.Equal(HttpStatusCode.Conflict, (await client.SendAsync(changed)).StatusCode);
        client.DefaultRequestHeaders.Add("X-Expected-User-Id", author.UserId.ToString());
        Assert.Equal(HttpStatusCode.NotFound, (await client.DeleteAsync($"{other}/{id}")).StatusCode);
        fixture.Telemetry.AssertOperations("comments.delete", "rejected/not_found",
            "rejected/account_changed", "rejected/not_found");
        Assert.Equal(Text, (await client.GetFromJsonAsync<Entry>(address))!.Text);

        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var revoke = new NpgsqlCommand(
            "REVOKE UPDATE (text, status) ON comments.comments FROM imageboard_api", db);
        await revoke.ExecuteNonQueryAsync();
        fixture.Telemetry.Clear();
        try
        {
            Assert.Equal(HttpStatusCode.InternalServerError, (await client.DeleteAsync(address)).StatusCode);
            fixture.Telemetry.AssertOperations("comments.delete", "incomplete");
            Assert.DoesNotContain(fixture.Telemetry.Logs, log => log.Id.Id == 7003);
            fixture.Telemetry.AssertNoLeaks("PrivateCommentMarker", "permission denied", "db.query.text");
        }
        finally
        {
            revoke.CommandText = "GRANT UPDATE (text, status) ON comments.comments TO imageboard_api";
            await revoke.ExecuteNonQueryAsync();
        }
        Assert.Equal(Text, (await client.GetFromJsonAsync<Entry>(address))!.Text);
    }
}
