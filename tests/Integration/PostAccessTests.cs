using System.Net;
using ImageBoard.Modules.Posts.Contracts;
using Microsoft.Extensions.DependencyInjection;
using Npgsql;
using Xunit;
using Xunit.Abstractions;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed class PostAccessTests(IdentityPostgresFixture fixture, ITestOutputHelper output)
    : IClassFixture<IdentityPostgresFixture>
{
    [Fact]
    public async Task CheckAndDirectReadRequireTheSamePublicReferences()
    {
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        var id = Guid.NewGuid();
        await using var command = new NpgsqlCommand("""
            INSERT INTO identity.accounts(id, username, normalized_username, password_hash)
            VALUES (@id, 'Reader', 'READER', 'dummy');
            INSERT INTO communities.communities(id, name, normalized_name, rules)
            VALUES (@id, 'Club', 'CLUB', 'rules');
            INSERT INTO posts.posts(id, author_id, community_id, text, published_at, is_hidden)
            VALUES (@id, @id, @id, repeat('x', 10000), now(), false);
            """, db);
        command.Parameters.AddWithValue("id", id);
        await command.ExecuteNonQueryAsync();

        using var scope = fixture.Services.CreateScope();
        var posts = scope.ServiceProvider.GetRequiredService<IPublicPosts>();
        var signals = fixture.Telemetry;
        await CompareAsync(Guid.NewGuid(), false, "missing");
        await CompareAsync(id, true, "community");
        await ChangeAsync("UPDATE posts.posts SET is_hidden = true");
        await CompareAsync(id, false, "hidden");
        await ChangeAsync("UPDATE posts.posts SET is_hidden = false, author_id = gen_random_uuid()");
        await CompareAsync(id, false, "missing author");
        await ChangeAsync("UPDATE posts.posts SET author_id = @id, community_id = gen_random_uuid()");
        await CompareAsync(id, false, "missing community");
        await ChangeAsync("UPDATE posts.posts SET community_id = NULL");
        await CompareAsync(id, true, "personal");
        await ChangeAsync("UPDATE posts.posts SET community_id = @id");

        // Любая попытка прочитать текст, профиль или названия завершится ошибкой PostgreSQL.
        await ChangeAsync("""
            REVOKE SELECT ON posts.posts, users.profiles, identity.accounts, communities.communities FROM imageboard_api;
            GRANT SELECT(id, author_id, community_id, is_hidden) ON posts.posts TO imageboard_api;
            GRANT SELECT(id) ON identity.accounts, communities.communities TO imageboard_api;
            """);
        signals.Clear();
        Assert.True(await posts.CanReadAsync(id, default));
        Assert.Equal(3, Commands());
        signals.AssertOperations("posts.can_read", "success");
        signals.AssertOperations("users.profile.exists", "success");
        signals.AssertOperations("identity.exists", "success");
        signals.AssertOperations("communities.exists", "success");

        signals.Clear();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            posts.CanReadAsync(id, new CancellationToken(canceled: true)));
        signals.AssertOperations("posts.can_read", "incomplete");

        await ChangeAsync("REVOKE SELECT(id) ON identity.accounts FROM imageboard_api");
        signals.Clear();
        var error = await Assert.ThrowsAsync<PostgresException>(() => posts.CanReadAsync(id, default));
        Assert.Equal(PostgresErrorCodes.InsufficientPrivilege, error.SqlState);
        signals.AssertOperations("posts.can_read", "incomplete");
        signals.AssertOperations("identity.exists", "incomplete");
        signals.AssertNoLeaks(id.ToString(), "Reader", "db.query.text");

        int Commands() => signals.Spans.Count(span => span.DisplayName == "postgresql.command");

        async Task CompareAsync(Guid postId, bool expected, string scenario)
        {
            signals.Clear();
            using var response = await fixture.Client.GetAsync($"/api/posts/{postId}");
            Assert.Equal(expected ? HttpStatusCode.OK : HttpStatusCode.NotFound, response.StatusCode);
            var direct = Commands();
            signals.Clear();
            Assert.Equal(expected, await posts.CanReadAsync(postId, default));
            signals.AssertOperations("posts.can_read", expected ? "success" : "rejected/not_found");
            output.WriteLine($"RECORD {scenario} direct={direct} check={Commands()}");
        }

        async Task ChangeAsync(string sql)
        {
            command.CommandText = sql;
            await command.ExecuteNonQueryAsync();
        }
    }
}
