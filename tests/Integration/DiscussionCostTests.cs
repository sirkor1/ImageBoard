using System.Data.Common;
using System.Net.Http.Json;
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
    private const int Size = 1001;
    private const int Limit = 20;
    private const string Post = "20000000-0000-4000-8000-000000000001";
    private const string Path = $"/api/posts/{Post}/comments/page";
    private readonly CommentCounter rows = new();
    private readonly PageCommand plans = new();
    private IdentityPostgresFixture fixture = null!;

    public Task InitializeAsync()
    {
        fixture = new() { Interceptors = [rows, plans] };
        return fixture.InitializeAsync();
    }

    public Task DisposeAsync() => fixture.DisposeAsync();

    [Theory]
    [InlineData("wide")]
    [InlineData("deep")]
    [InlineData("roots")]
    public async Task OnlyRequestedLevelIsMaterializedAndAuthorsAreBatched(string shape)
    {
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
                CASE WHEN @shape <> 'roots' AND n > 1
                     THEN lpad((CASE WHEN @shape = 'deep' THEN n-1 ELSE 1 END)::text, 32, '0')::uuid END,
                lpad((1 + n % 16)::text, 32, '0')::uuid, repeat('x', 160), '2026-01-01T00:00:00Z',
                CASE WHEN @shape = 'deep' THEN n-1 WHEN n = 1 OR @shape = 'roots' THEN 0 ELSE 1 END, 0
            FROM generate_series(1, @size) n;
            ANALYZE comments.comments;
            """, db);
        seed.Parameters.AddWithValue("post", Guid.Parse(Post));
        seed.Parameters.AddWithValue("shape", shape);
        seed.Parameters.AddWithValue("size", Size);
        await seed.ExecuteNonQueryAsync();

        var roots = shape == "roots";
        var first = await MeasureAsync(db, shape + "-open", Path, 1, roots ? Limit : 1, null, roots);
        Assert.Equal(!roots, first.Items[0].HasReplies);
        if (!roots)
        {
            var replies = Path + "?parentId=" + Id(1);
            first = await MeasureAsync(db, shape + "-replies", replies, 2, shape == "wide" ? Limit : 1, Id(1), shape == "wide");
            if (shape == "deep")
            {
                var old = await MeasureAsync(db, "deep-last", Path + "?parentId=" + Id(1000), 1001, 1, Id(1000), false);
                Assert.Equal(1000, old.Items[0].Depth);
                Assert.False(old.Items[0].CanReply);
                Assert.False(old.Items[0].HasReplies);
                fixture.Telemetry.Clear();
                rows.Count = 0;
                var context = await fixture.Client.GetFromJsonAsync<Item[]>(
                    $"/api/posts/{Post}/comments/context?commentId={Id(Size)}");
                Assert.Equal(Enumerable.Range(Size - 49, 50).Reverse().Select(Id),
                    Assert.IsType<Item[]>(context).Select(item => item.Id));
                Assert.Equal(50, rows.Count);
                fixture.Telemetry.AssertOperations("identity.usernames", "success");
                Assert.InRange(fixture.Telemetry.Spans.Count(span => span.DisplayName == "postgresql.command"), 1, 5);
            }

            // Скрываем только текст корня. Выборка разрешённых детей сохраняет порядок и ссылку.
            await using var hide = new NpgsqlCommand("""
                UPDATE comments.comments SET text = 'Комментарий удалён модератором', status = 2 WHERE id = @root
                """, db);
            hide.Parameters.AddWithValue("root", Id(1));
            Assert.Equal(1, await hide.ExecuteNonQueryAsync());
            var hidden = Assert.Single((await ReadAsync(Path)).Items);
            Assert.Equal("DeletedByModerator", hidden.Status);
            Assert.Equal("Комментарий удалён модератором", hidden.Text);
            Assert.True(hidden.HasReplies);
            Assert.Equal(first.Items, (await ReadAsync(replies)).Items);
            if (shape == "deep") return;
        }

        // Сравниваем первые две страницы на одном индексе, затем проходим уровень до конца.
        var parent = roots ? (Guid?)null : Id(1);
        var nextUrl = roots ? Path + "?cursor=" : Path + "?parentId=" + parent + "&cursor=";
        var start = roots ? 1 : 2;
        var page = await MeasureAsync(db, shape + "-next", nextUrl + first.NextCursor, start + Limit, Limit, parent, true);
        var next = start + 2 * Limit;
        while (next <= Size)
        {
            Assert.NotEmpty(page.NextCursor!);
            page = await ReadAsync(nextUrl + page.NextCursor);
            Check(page, next, Math.Min(Limit, Size - next + 1), parent);
            next += Limit;
        }
        Assert.Null(page.NextCursor);
    }

    private async Task<Page> ReadAsync(string url) =>
        Assert.IsType<Page>(await fixture.Client.GetFromJsonAsync<Page>(url));

    private async Task<Page> MeasureAsync(NpgsqlConnection db, string scenario, string url, int start, int count,
        Guid? parent, bool more)
    {
        plans.Capture = true;
        await fixture.Client.GetByteArrayAsync(url);
        await plans.ExplainAsync(db, scenario, output);
        Page? page = null;
        for (var run = 1; run <= 3; run++)
        {
            fixture.Telemetry.Clear();
            rows.Count = 0;
            var before = GC.GetTotalAllocatedBytes(precise: true);
            var bytes = await fixture.Client.GetByteArrayAsync(url);
            var allocated = GC.GetTotalAllocatedBytes(precise: true) - before;
            var commands = fixture.Telemetry.Spans.Count(s => s.DisplayName == "postgresql.command");
            output.WriteLine($"RECORD {scenario} run={run} rows={rows.Count} commands={commands} bytes={bytes.Length} allocated={allocated}");
            Assert.Equal(count + (more ? 1 : 0), rows.Count);
            Assert.InRange(commands, 1, parent.HasValue ? 6 : 5);
            fixture.Telemetry.AssertOperations("comments.page", "success");
            fixture.Telemetry.AssertOperations("users.profile.display_names", "success");
            fixture.Telemetry.AssertOperations("identity.usernames", "success");
            page = Assert.IsType<Page>(JsonSerializer.Deserialize<Page>(bytes, JsonSerializerOptions.Web));
            Check(page, start, count, parent);
            Assert.Equal(more, !string.IsNullOrEmpty(page.NextCursor));
        }
        return page!;
    }

    private static void Check(Page page, int start, int count, Guid? parent)
    {
        Assert.Equal(Enumerable.Range(start, count).Select(Id), page.Items.Select(item => item.Id));
        for (var i = 0; i < count; i++)
        {
            var item = page.Items[i];
            Assert.Equal(parent, item.ParentId);
            Assert.Equal($"reader{1 + (start + i) % 16}", item.Author.DisplayName);
        }
    }

    private static Guid Id(int n) => Guid.ParseExact(n.ToString("D32"), "N");

    private sealed record Page(Item[] Items, string? NextCursor);
    private sealed record Item(Guid Id, Guid? ParentId, int Depth, string Status, string Text, Author Author,
        bool CanReply, bool HasReplies);
    private sealed record Author(string DisplayName);

    // Перехватываем только SELECT страницы при прогреве, вне измеряемого запроса.
    private sealed class PageCommand : DbCommandInterceptor
    {
        public bool Capture { get; set; }
        private NpgsqlCommand? query;

        public override ValueTask<InterceptionResult<DbDataReader>> ReaderExecutingAsync(DbCommand command,
            CommandEventData eventData, InterceptionResult<DbDataReader> result, CancellationToken cancellationToken = default)
        {
            if (Capture && command.CommandText.Contains("comments.comments", StringComparison.Ordinal)
                && command.CommandText.Contains("ORDER BY", StringComparison.Ordinal))
            {
                query = ((NpgsqlCommand)command).Clone();
                Capture = false;
            }
            return ValueTask.FromResult(result);
        }

        public async Task ExplainAsync(NpgsqlConnection db, string scenario, ITestOutputHelper output)
        {
            await using var command = Assert.IsType<NpgsqlCommand>(query);
            query = null;
            command.Connection = db;
            command.CommandText = "EXPLAIN (ANALYZE, BUFFERS) " + command.CommandText;
            output.WriteLine($"PLAN {scenario}");
            await using var reader = await command.ExecuteReaderAsync();
            while (await reader.ReadAsync()) output.WriteLine("PLAN " + reader.GetString(0));
        }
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
