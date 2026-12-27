using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using ImageBoard.Modules.Comments.Contracts;
using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Modules.Voting;
using ImageBoard.Modules.Voting.Features;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed class VotingTests(IdentityPostgresFixture fixture) : IClassFixture<IdentityPostgresFixture>
{
    [Theory]
    [InlineData("post")]
    [InlineData("comment")]
    public async Task GuestCannotChangeScoreInEitherDirection(string kind)
    {
        using var owner = fixture.CreateClient();
        await SignInAsync(owner);
        var id = await TargetAsync(owner, kind);
        using var guest = fixture.CreateClient();
        fixture.Telemetry.Clear();
        foreach (var value in new[] { -1, 1 })
        {
            using var response = await guest.PutAsJsonAsync($"/api/votes/{kind}/{id}", new { value });
            Assert.Equal(HttpStatusCode.Unauthorized, response.StatusCode);
            Assert.Equal(new Item(id, 0, 0), Assert.Single((await ReadAsync(guest, kind, id)).Items));
        }
        fixture.Telemetry.AssertOperations("voting.enqueue");
    }

    [Theory]
    [InlineData("post")]
    [InlineData("comment")]
    public async Task AuthorCanVoteOnceChangeAndCancelWhileEveryoneSeesTheScore(string kind)
    {
        using var owner = fixture.CreateClient();
        using var reader = fixture.CreateClient();
        var user = await SignInAsync(owner);
        await SignInAsync(reader);
        var id = await TargetAsync(owner, kind);
        var signals = fixture.Telemetry;
        signals.Clear();

        Assert.Equal(new Item(id, 0, 0), Assert.Single((await ReadAsync(fixture.Client, kind, id)).Items));
        foreach (var value in new[] { -1, -1, 1, 0, 0 })
            Assert.Equal(new Item(id, value, value), await SetAsync(owner, kind, id, value));
        Assert.Equal(new Item(id, 1, 1), await SetAsync(reader, kind, id, 1));
        Assert.Equal(new Item(id, 0, -1), await SetAsync(owner, kind, id, -1));
        var page = await ReadAsync(owner, kind, id, Guid.NewGuid(), id);
        Assert.Equal(user, page.ViewerId);
        Assert.Equal(new Item(id, 0, -1), Assert.Single(page.Items));
        Assert.Equal(1, Assert.Single((await ReadAsync(reader, kind, id)).Items).Choice);
        Assert.Equal(new Item(id, 1, 0), await SetAsync(owner, kind, id, 0));
        var guest = await ReadAsync(fixture.Client, kind, id);
        Assert.Null(guest.ViewerId);
        Assert.Equal(new Item(id, 1, 0), Assert.Single(guest.Items));
        signals.AssertOperations("voting.enqueue", Enumerable.Repeat("success", 8).ToArray());
        signals.AssertOperations("voting.summary", Enumerable.Repeat("success", 12).ToArray());
        Assert.Equal(6, signals.Logs.Count(log => log.Id is { Id: 8001, Name: "VoteChanged" }));
        signals.AssertNoLeaks(user.ToString(), id.ToString(), "db.query.text", "INSERT INTO voting.");
    }

    [Theory]
    [InlineData("post")]
    [InlineData("comment")]
    public async Task ConcurrentFirstVotesKeepExactlyOneChoicePerUserAndAnExactScore(string kind)
    {
        using var author = fixture.CreateClient();
        using var other = fixture.CreateClient();
        await SignInAsync(author);
        await SignInAsync(other);
        var id = await TargetAsync(author, kind);
        fixture.Telemetry.Clear();
        await Task.WhenAll(Enumerable.Range(0, 24).Select(i =>
            EnqueueAsync(i % 3 == 0 ? other : author, kind, id, i % 2 == 0 ? 1 : -1)));
        await WaitForVotesAsync(24);

        var batches = fixture.Telemetry.Spans.Count(span => span.DisplayName == "voting.batch");
        Assert.InRange(batches, 1, 24);
        fixture.Telemetry.AssertOperations("voting.batch", Enumerable.Repeat("success", batches).ToArray());
        fixture.Telemetry.AssertOperations("voting.enqueue", Enumerable.Repeat("success", 24).ToArray());

        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var command = new NpgsqlCommand("""
            SELECT count(*), count(DISTINCT user_id), sum(value), score
            FROM voting.votes JOIN voting.scores USING (kind, target_id)
            WHERE kind = @kind AND target_id = @id GROUP BY score
            """, db);
        command.Parameters.AddWithValue("kind", kind);
        command.Parameters.AddWithValue("id", id);
        await using var rows = await command.ExecuteReaderAsync();
        Assert.True(await rows.ReadAsync());
        Assert.Equal(2, rows.GetInt64(0));
        Assert.Equal(2, rows.GetInt64(1));
        Assert.Equal(rows.GetInt64(2), rows.GetInt64(3));
        Assert.Equal(rows.GetInt64(3), Assert.Single((await ReadAsync(author, kind, id)).Items).Score);
        Assert.False(await rows.ReadAsync());
    }

    [Fact]
    public async Task OverlappingWorkersKeepIndependentVotesWhenChangesAndCancellationsCross()
    {
        using var owner = fixture.CreateClient();
        await SignInAsync(owner);
        var post = await TargetAsync(owner, "post");
        var users = Enumerable.Range(1, 4).Select(n => Guid.Parse($"10000000-0000-4000-8000-{n:D12}")).ToArray();
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(20));
        var token = timeout.Token;
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync(token);
        await using var sql = new NpgsqlCommand("""
            INSERT INTO voting.scores VALUES ('post', @post, -4);
            INSERT INTO voting.votes SELECT 'post', @post, u, -1 FROM unnest(@users) u;
            """, db);
        sql.Parameters.AddWithValue("post", post);
        sql.Parameters.AddWithValue("users", users);
        await sql.ExecuteNonQueryAsync(token);

        // Первая реплика меняет A и C, отменяет B. Вторая меняет B и D, отменяет A.
        // Удерживаем C и D, пока обе реплики не дошли до записи. Без общей блокировки
        // каждая уже захватила свою строку A или B и затем попытается удалить чужую.
        await using var gate = await db.BeginTransactionAsync(token);
        sql.CommandText = "SELECT 1 FROM voting.votes WHERE target_id = @post AND user_id >= @third FOR UPDATE";
        sql.Parameters.AddWithValue("third", users[2]);
        await sql.ExecuteNonQueryAsync(token);
        const string app = "overlapping-vote-workers";
        var first = RunWorkerAsync(0);
        var second = RunWorkerAsync(1);
        try
        {
            await using var monitor = new NpgsqlConnection(fixture.ConnectionString);
            await monitor.OpenAsync(token);
            await using var waiting = new NpgsqlCommand("""
                SELECT count(*) FROM pg_stat_activity
                WHERE application_name = @app AND wait_event_type = 'Lock'
                """, monitor);
            waiting.Parameters.AddWithValue("app", app);
            while ((long)(await waiting.ExecuteScalarAsync(token))! != 2)
                await Task.Delay(10, token);
        }
        finally
        {
            await gate.RollbackAsync(CancellationToken.None);
            await Task.WhenAll(first, second);
        }

        sql.CommandText = """
            SELECT count(*) FILTER (WHERE user_id >= @third AND value = 1), sum(value), score
            FROM voting.votes JOIN voting.scores USING (kind, target_id)
            WHERE target_id = @post GROUP BY score
            """;
        await using var rows = await sql.ExecuteReaderAsync(token);
        Assert.True(await rows.ReadAsync(token));
        Assert.Equal(2L, rows.GetInt64(0));
        Assert.Equal(3L, rows.GetInt64(1));
        Assert.Equal(rows.GetInt64(1), rows.GetInt64(2));

        async Task RunWorkerAsync(int index)
        {
            await using var scope = fixture.Services.CreateAsyncScope();
            var source = scope.ServiceProvider;
            var settings = new NpgsqlConnectionStringBuilder(
                ModuleDatabases.Resolve(source, "voting").Database.GetConnectionString())
            {
                ApplicationName = app
            };
            var services = new ServiceCollection();
            services.AddLogging();
            services.AddMetrics();
            services.AddSingleton<OperationObserver>();
            services.AddSingleton(source.GetRequiredService<IPublicPosts>());
            services.AddSingleton(source.GetRequiredService<IPublicComments>());
            services.AddVotingModule((_, options) => options.UseNpgsql(settings.ConnectionString));
            await using var provider = services.BuildServiceProvider();
            var queue = provider.GetRequiredService<IVoteQueue>();
            Assert.Null(queue.Enqueue("post", post, users[index], null, 1));
            Assert.Null(queue.Enqueue("post", post, users[1 - index], null, 0));
            Assert.Null(queue.Enqueue("post", post, users[index + 2], null, 1));
            var worker = provider.GetRequiredService<IHostedService>();
            await worker.StartAsync(token);
            await worker.StopAsync(token);
        }
    }

    [Fact]
    public async Task MixedBatchPreservesIndependentVotesAndOmitsMissingTargets()
    {
        using var owner = fixture.CreateClient();
        using var reader = fixture.CreateClient();
        await SignInAsync(owner);
        await SignInAsync(reader);
        var post = await TargetAsync(owner, "post");
        var comment = await TargetAsync(owner, "comment");
        var other = await TargetAsync(owner, "post");
        await SetAsync(reader, "post", other, -1);
        fixture.Telemetry.Clear();
        await Task.WhenAll(EnqueueAsync(owner, "post", post, 1), EnqueueAsync(reader, "post", post, 1),
            EnqueueAsync(owner, "comment", comment, -1), EnqueueAsync(reader, "post", other, 0),
            EnqueueAsync(reader, "post", Guid.NewGuid(), 1));
        await WaitForVotesAsync(5);
        Assert.Single(fixture.Telemetry.Logs, log => log.Id.Name == "VoteRejected");
        Assert.Equal([new Item(post, 2, 1), new Item(other, 0, 0)], (await ReadAsync(reader, "post", post, other)).Items);
        Assert.Equal(new Item(comment, -1, -1), Assert.Single((await ReadAsync(owner, "comment", comment)).Items));
    }

    [Fact]
    public async Task DeletedParentAndHiddenPostDoNotExposeScoresOrAcceptVotes()
    {
        using var client = fixture.CreateClient();
        var user = await SignInAsync(client);
        client.DefaultRequestHeaders.Add("X-Expected-User-Id", user.ToString());
        var post = await TargetAsync(client, "post");
        var path = $"/api/posts/{post}/comments";
        var parent = await CreateAsync(client, path, new { text = "Корень" });
        var reply = await CreateAsync(client, path, new { text = "Ответ", parentId = parent });
        await SetAsync(client, "comment", parent, 1);
        using var deleted = await client.DeleteAsync($"{path}/{parent}");
        deleted.EnsureSuccessStatusCode();
        await SetAsync(client, "comment", reply, 1);
        Assert.Equal(reply, Assert.Single((await ReadAsync(client, "comment", parent, reply)).Items).Id);
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var hide = new NpgsqlCommand("UPDATE posts.posts SET is_hidden = true WHERE id = @id", db);
        hide.Parameters.AddWithValue("id", post);
        var signals = fixture.Telemetry;
        signals.Clear();
        await DeniedAsync("comment", parent);
        Assert.Equal(1, await hide.ExecuteNonQueryAsync());
        await DeniedAsync("post", post);
        await DeniedAsync("comment", reply);
        await DeniedAsync("post", Guid.NewGuid());
        await WaitForVotesAsync(4);
        signals.AssertOperations("voting.enqueue", Enumerable.Repeat("success", 4).ToArray());
        hide.CommandText = "SELECT value FROM voting.votes WHERE target_id = @target";
        hide.Parameters.AddWithValue("target", parent);
        Assert.Equal((short)1, await hide.ExecuteScalarAsync());
        Assert.Equal(4, signals.Logs.Count(log => log.Id is { Id: 8002, Name: "VoteRejected" }));

        async Task DeniedAsync(string kind, Guid id)
        {
            using var response = await client.PutAsJsonAsync($"/api/votes/{kind}/{id}", new { value = -1 });
            Assert.Equal(HttpStatusCode.Accepted, response.StatusCode);
            Assert.Empty((await ReadAsync(client, kind, id)).Items);
        }
    }

    [Fact]
    public async Task RejectsGuestsWrongAccountAndInvalidInput()
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var id = await TargetAsync(client, "post");
        var path = $"/api/votes/post/{id}";
        using var guest = await fixture.Client.PutAsJsonAsync(path, new { value = 1 });
        Assert.Equal(HttpStatusCode.Unauthorized, guest.StatusCode);
        foreach (var body in new object[] { new { }, new { value = 2 }, new { value = -2 }, new { value = 0.1 } })
        {
            using var response = await client.PutAsJsonAsync(path, body);
            Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
        }
        foreach (var ids in new[] { Array.Empty<Guid>(), new[] { Guid.Empty }, Enumerable.Repeat(id, 51).ToArray() })
        {
            using var response = await client.PostAsJsonAsync("/api/votes/post/summary", new { ids });
            Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
        }
        client.DefaultRequestHeaders.Add("X-Expected-User-Id", Guid.NewGuid().ToString());
        fixture.Telemetry.Clear();
        using var mismatch = await client.PutAsJsonAsync(path, new { value = 1 });
        Assert.Equal(HttpStatusCode.Conflict, mismatch.StatusCode);
        Assert.Equal("account_changed", (await mismatch.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("code").GetString());
        fixture.Telemetry.AssertOperations("voting.enqueue", "rejected/account_changed");
        Assert.Equal(0, Assert.Single((await ReadAsync(fixture.Client, "post", id)).Items).Score);
    }

    [Fact]
    public async Task SummaryUsesBoundedQueriesForOneOrFiftyTargets()
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var post = await TargetAsync(client, "post");
        var ids = new List<Guid>();
        for (var i = 0; i < 50; i++)
            ids.Add(await CreateAsync(client, $"/api/posts/{post}/comments", new { text = $"Ответ {i}" }));
        await SetAsync(client, "comment", ids[^1], -1);
        foreach (var count in new[] { 1, 50 })
        {
            fixture.Telemetry.Clear();
            var page = await ReadAsync(fixture.Client, "comment", ids.TakeLast(count).ToArray());
            Assert.Equal(ids.TakeLast(count), page.Items.Select(item => item.Id));
            Assert.Equal(-1, page.Items[^1].Score);
            Assert.InRange(fixture.Telemetry.Spans.Count(span => span.DisplayName == "postgresql.command"), 1, 6);
        }
    }

    [Fact]
    public async Task AcceptanceDoesNotWaitForDatabaseAndLastQueuedChoiceWins()
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var id = await TargetAsync(client, "post");
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var transaction = await db.BeginTransactionAsync();
        await using var command = new NpgsqlCommand("LOCK TABLE voting.votes IN ACCESS EXCLUSIVE MODE", db);
        await command.ExecuteNonQueryAsync();
        fixture.Telemetry.Clear();
        foreach (var value in new[] { -1, 0, 1, -1, 1 })
            await EnqueueAsync(client, "post", id, value).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.DoesNotContain(fixture.Telemetry.Logs, log => log.Id.Name == "VoteChanged");
        await transaction.RollbackAsync();
        await WaitForVotesAsync(5);
        // Пока первая запись ждала блокировку, остальные команды уже попали в очередь.
        // В отличие от гонки HTTP-запросов здесь объединение не зависит от планировщика.
        Assert.InRange(fixture.Telemetry.Spans.Count(span => span.DisplayName == "voting.batch"), 1, 2);
        Assert.Equal(new Item(id, 1, 1), Assert.Single((await ReadAsync(client, "post", id)).Items));
    }

    [Fact]
    public void FullQueueRefusesNewVotesWithoutDroppingAcceptedOnes()
    {
        var services = new ServiceCollection();
        services.AddLogging();
        services.AddMetrics();
        services.AddSingleton<OperationObserver>();
        services.AddVotingModule((_, _) => { });
        using var provider = services.BuildServiceProvider();
        var queue = provider.GetRequiredService<IVoteQueue>();
        var user = Guid.NewGuid();
        for (var i = 0; i < 1024; i++)
            Assert.Null(queue.Enqueue("post", Guid.NewGuid(), user, user, 1));
        Assert.Equal(VoteRejection.QueueFull, queue.Enqueue("post", Guid.NewGuid(), user, user, 1));
    }

    [Fact]
    public async Task GracefulShutdownDrainsAcceptedVotesAndClosesTheWriter()
    {
        var isolated = new IdentityPostgresFixture();
        await isolated.InitializeAsync();
        try
        {
            using var client = isolated.CreateClient();
            await SignInAsync(client);
            var id = await TargetAsync(client, "post");
            var worker = isolated.Services.GetServices<IHostedService>()
                .Single(service => service.GetType().Assembly == typeof(VotingModule).Assembly);
            await EnqueueAsync(client, "post", id, 1);
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
            await worker.StopAsync(timeout.Token);
            Assert.Equal(new Item(id, 1, 1), Assert.Single((await ReadAsync(client, "post", id)).Items));
            using var rejected = await client.PutAsJsonAsync($"/api/votes/post/{id}", new { value = -1 });
            Assert.Equal(HttpStatusCode.ServiceUnavailable, rejected.StatusCode);
            isolated.Telemetry.AssertOperations("voting.enqueue", "success", "rejected/queue_full");
        }
        finally
        {
            await isolated.DisposeAsync();
        }
    }

    [Fact]
    public async Task FailedWriteRollsBackAndDoesNotLeakSql()
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var id = await TargetAsync(client, "post");
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var command = new NpgsqlCommand("REVOKE INSERT ON voting.votes FROM imageboard_api", db);
        await command.ExecuteNonQueryAsync();
        fixture.Telemetry.Clear();
        try
        {
            using var response = await client.PutAsJsonAsync($"/api/votes/post/{id}", new { value = 1 });
            Assert.Equal(HttpStatusCode.Accepted, response.StatusCode);
            await WaitForVotesAsync(1);
            fixture.Telemetry.AssertOperations("voting.enqueue", "success");
            fixture.Telemetry.AssertOperations("voting.batch", "failed");
            Assert.DoesNotContain(fixture.Telemetry.Logs, log => log.Id.Name == "VoteChanged");
            Assert.Equal("VoteBatchFailed", Assert.Single(fixture.Telemetry.Logs, log => log.Level == LogLevel.Error).Id.Name);
            fixture.Telemetry.AssertNoLeaks("permission denied", id.ToString(), "db.query.text", "UPDATE voting.");
        }
        finally
        {
            command.CommandText = "GRANT INSERT ON voting.votes TO imageboard_api";
            await command.ExecuteNonQueryAsync();
        }
        command.CommandText = "SELECT count(*) FROM voting.scores WHERE kind = 'post' AND target_id = @id";
        command.Parameters.AddWithValue("id", id);
        Assert.Equal(0L, await command.ExecuteScalarAsync());
        Assert.Equal(new Item(id, 1, 1), await SetAsync(client, "post", id, 1));
    }

    private sealed record Item(Guid Id, long Score, int Choice);
    private sealed record Page(Guid? ViewerId, Item[] Items);

    private static async Task<Page> ReadAsync(HttpClient client, string kind, params Guid[] ids)
    {
        using var response = await client.PostAsJsonAsync($"/api/votes/{kind}/summary", new { ids });
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.True(response.Headers.CacheControl?.NoStore);
        return Assert.IsType<Page>(await response.Content.ReadFromJsonAsync<Page>());
    }

    private async Task<Item> SetAsync(HttpClient client, string kind, Guid id, int value)
    {
        var expected = Processed() + 1;
        await EnqueueAsync(client, kind, id, value);
        await WaitForVotesAsync(expected);
        return Assert.Single((await ReadAsync(client, kind, id)).Items);
    }

    private static async Task EnqueueAsync(HttpClient client, string kind, Guid id, int value)
    {
        using var response = await client.PutAsJsonAsync($"/api/votes/{kind}/{id}", new { value });
        Assert.Equal(HttpStatusCode.Accepted, response.StatusCode);
        Assert.Empty(await response.Content.ReadAsByteArrayAsync());
        Assert.True(response.Headers.CacheControl?.NoStore);
    }

    private int Processed() => fixture.Telemetry.Logs
        .Where(log => log.Id.Name is "VoteBatchCompleted" or "VoteBatchFailed")
        .Sum(log => (int)log.Fields["Received"]!);

    private async Task WaitForVotesAsync(int expected)
    {
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        bool Completed() => Processed() >= expected &&
            fixture.Telemetry.Spans.Count(span => span.DisplayName == "voting.batch") ==
            fixture.Telemetry.Logs.Count(log => log.Id.Name is "VoteBatchCompleted" or "VoteBatchFailed");
        while (!Completed() && !timeout.IsCancellationRequested)
            await Task.Delay(10);
        Assert.True(Completed(), $"Обработано {Processed()} из {expected} голосов");
        Assert.Equal(expected, Processed());
    }

    private static async Task<Guid> SignInAsync(HttpClient client)
    {
        var credentials = new { username = $"User_{Guid.NewGuid():N}"[..24], password = "Sparrows over snow 27" };
        using var registered = await client.PostAsJsonAsync("/api/identity/accounts", credentials);
        Assert.Equal(HttpStatusCode.Created, registered.StatusCode);
        using var signedIn = await client.PostAsJsonAsync("/api/identity/session", credentials);
        Assert.Equal(HttpStatusCode.OK, signedIn.StatusCode);
        return (await registered.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("userId").GetGuid();
    }

    private static async Task<Guid> TargetAsync(HttpClient client, string kind)
    {
        var post = await CreateAsync(client, "/api/posts", new { communityId = (Guid?)null, text = "Публикация" });
        return kind == "post" ? post : await CreateAsync(client, $"/api/posts/{post}/comments", new { text = "Ответ" });
    }

    private static async Task<Guid> CreateAsync(HttpClient client, string path, object payload)
    {
        using var response = await client.PostAsJsonAsync(path, payload);
        Assert.Equal(HttpStatusCode.Created, response.StatusCode);
        return (await response.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("id").GetGuid();
    }
}
