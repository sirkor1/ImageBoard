using System.Net.Http.Json;
using System.Text.Json;
using ImageBoard.Modules.Posts.Contracts;
using Microsoft.Extensions.DependencyInjection;
using Npgsql;
using Xunit;
using Xunit.Abstractions;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed class PostPageCostTests(IdentityPostgresFixture fixture, ITestOutputHelper output)
    : IClassFixture<IdentityPostgresFixture>
{
    [Fact]
    public async Task BoundedCommandsAfterOneThousandInaccessiblePosts()
    {
        const string author = "00000000-0000-4000-8000-000000000001";
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var seed = new NpgsqlCommand("""
            INSERT INTO identity.accounts VALUES (@author, 'Reader', 'READER', 'dummy');
            INSERT INTO posts.posts (id, author_id, text, published_at, is_hidden)
            SELECT lpad(n::text, 32, '0')::uuid, @author, n::text, '2026-01-01T00:00:00Z', false
            FROM generate_series(1, 1060) n;
            """, db);
        seed.Parameters.AddWithValue("author", Guid.Parse(author));
        await seed.ExecuteNonQueryAsync();

        var counts = new List<int>();
        foreach (var scenario in new[] { "visible", "author", "community" })
        {
            if (scenario != "visible")
            {
                seed.CommandText = scenario == "author"
                    ? "UPDATE posts.posts SET author_id = id WHERE text::int > 60"
                    : "UPDATE posts.posts SET author_id = @author, community_id = id WHERE text::int > 60";
                Assert.Equal(1000, await seed.ExecuteNonQueryAsync());
            }
            foreach (var limit in new[] { 1, 10, 50, 0 })
            {
                var profile = limit == 0;
                var url = profile ? $"/api/posts/author/{author}" : $"/api/feed/fresh?limit={limit}";
                fixture.Telemetry.Clear();
                var result = await fixture.Client.GetFromJsonAsync<JsonElement>(url);
                var count = fixture.Telemetry.Spans.Count(span => span.DisplayName == "postgresql.command");
                counts.Add(count);
                output.WriteLine($"RECORD {scenario} {(profile ? "profile" : limit)} commands={count}");
                var last = scenario == "visible" ? 1060 : 60;
                var size = profile ? 10 : limit;
                Assert.Equal(Enumerable.Range(0, size).Select(i => (last - i).ToString()),
                    result.GetProperty("items").EnumerateArray().Select(i => i.GetProperty("preview").GetString()));
                Assert.True(profile ? result.GetProperty("hasMore").GetBoolean() :
                    !string.IsNullOrEmpty(result.GetProperty("nextCursor").GetString()));
            }
        }
        Assert.All(counts.Take(4), count => Assert.InRange(count, 1, 4));
        Assert.All(counts.Skip(4), count => Assert.InRange(count, 1, 21));
    }

    [Fact]
    public async Task CancelledReadDoesNotReturnPartialResults()
    {
        using var scope = fixture.Services.CreateScope();
        var posts = scope.ServiceProvider.GetRequiredService<IPublicPosts>();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            posts.ReadLatestAsync(2, null, new CancellationToken(canceled: true)));
    }
}
