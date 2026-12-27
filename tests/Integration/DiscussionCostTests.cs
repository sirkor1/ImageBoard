using System.Text.Json;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Diagnostics;
using Npgsql;
using Xunit;
using Xunit.Abstractions;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed class DiscussionCostTests(ITestOutputHelper output) : IAsyncLifetime
{
    private readonly CommentCounter rows = new();
    private IdentityPostgresFixture fixture = null!;

    public Task InitializeAsync()
    {
        fixture = new() { Interceptors = [rows] };
        return fixture.InitializeAsync();
    }

    public Task DisposeAsync() => fixture.DisposeAsync();

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task WholeDiscussionBaseline(bool deep)
    {
        const int size = 1001;
        var post = Guid.Parse("20000000-0000-4000-8000-000000000001");
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var seed = new NpgsqlCommand("""
            INSERT INTO identity.accounts(id, username, normalized_username, password_hash)
            SELECT lpad(n::text, 32, '0')::uuid, 'reader' || n, 'READER' || n, 'dummy'
            FROM generate_series(1, 16) n;
            INSERT INTO posts.posts(id, author_id, text, published_at, is_hidden)
            VALUES (@post, lpad('1', 32, '0')::uuid, 'Topic', '2026-01-01Z', false);
            INSERT INTO comments.comments(id, post_id, parent_id, author_id, text, created_at, depth, status)
            SELECT lpad(n::text, 32, '0')::uuid, @post,
                CASE WHEN n > 1 THEN lpad((CASE WHEN @deep THEN n-1 ELSE 1 END)::text, 32, '0')::uuid END,
                lpad((1 + n % 16)::text, 32, '0')::uuid, repeat('x', 160), '2026-01-01T00:00:00Z',
                CASE WHEN @deep THEN n-1 WHEN n = 1 THEN 0 ELSE 1 END, 0
            FROM generate_series(1, @size) n;
            """, db);
        seed.Parameters.AddWithValue("post", post);
        seed.Parameters.AddWithValue("deep", deep);
        seed.Parameters.AddWithValue("size", size);
        await seed.ExecuteNonQueryAsync();

        var path = $"/api/posts/{post}/comments";
        await fixture.Client.GetByteArrayAsync(path);
        for (var run = 1; run <= 3; run++)
        {
            fixture.Telemetry.Clear();
            rows.Count = 0;
            var start = GC.GetTotalAllocatedBytes(precise: true);
            var bytes = await fixture.Client.GetByteArrayAsync(path);
            var allocated = GC.GetTotalAllocatedBytes(precise: true) - start;
            var commands = fixture.Telemetry.Spans.Count(s => s.DisplayName == "postgresql.command");
            output.WriteLine($"RECORD deep={deep} run={run} rows={rows.Count} commands={commands} bytes={bytes.Length} allocated={allocated}");
            Assert.Equal(size, rows.Count);
            Assert.InRange(commands, 1, 6);
            fixture.Telemetry.AssertOperations("identity.usernames", "success");
            using var json = JsonDocument.Parse(bytes);
            Assert.Equal(size, json.RootElement.GetArrayLength());
            var n = 0;
            foreach (var item in json.RootElement.EnumerateArray())
            {
                n++;
                Assert.Equal(Id(n), item.GetProperty("id").GetGuid());
                Assert.Equal($"reader{1 + n % 16}", item.GetProperty("author").GetProperty("displayName").GetString());
                var parent = item.GetProperty("parentId");
                if (n == 1) Assert.Equal(JsonValueKind.Null, parent.ValueKind);
                else Assert.Equal(Id(deep ? n - 1 : 1), parent.GetGuid());
            }
        }

        static Guid Id(int n) => Guid.ParseExact(n.ToString("D32"), "N");
    }

    private sealed class CommentCounter : IMaterializationInterceptor
    {
        public int Count { get; set; }
        public object InitializedInstance(MaterializationInterceptionData data, object entity)
        {
            if (data.EntityType.GetSchema() == "comments") Count++;
            return entity;
        }
    }
}
