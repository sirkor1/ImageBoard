using System.Data.Common;
using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.EntityFrameworkCore.Diagnostics;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Xunit;

namespace ImageBoard.IntegrationTests;

public sealed partial class ModerationTests
{
    private IConfiguration Config => fixture.Services.GetRequiredService<IConfiguration>();
    private static string Decision(Guid report) => $"{Reports}/{report}/decision";
    private static Task<HttpResponseMessage> DecideAsync(HttpClient client, Guid report, string action) =>
        client.PutAsJsonAsync(Decision(report), new { action });

    [Fact]
    public async Task LocalAssignmentScopesQueueCursorJournalAndActionsEvenAfterPostIsHidden()
    {
        using var owner = fixture.CreateClient();
        using var local = fixture.CreateClient();
        using var global = fixture.CreateClient();
        await LoginAsync(owner);
        var moderator = await LoginAsync(local);
        Config[Moderator] = (await LoginAsync(global)).ToString();
        var club = await CreateAsync(owner, "/api/communities", new { name = "Клуб решений", rules = "Правила" });
        var other = await CreateAsync(owner, "/api/communities", new { name = "Соседи", rules = "Правила" });
        var key = $"Communities:ModeratorIds:{club}:0";
        Config[key] = moderator.ToString();
        var post = await CreateAsync(owner, "/api/posts", new { communityId = club, text = "Первый" });
        var foreign = await CreateAsync(owner, "/api/posts", new { communityId = other, text = "Чужой" });
        var solo = await CreateAsync(owner, "/api/posts", new { communityId = (Guid?)null, text = "Вне" });
        var outside = await IdAsync(await SubmitAsync(owner, "post", solo));
        var another = await IdAsync(await SubmitAsync(owner, "post", foreign));
        var report = await IdAsync(await SubmitAsync(owner, "post", post));

        Assert.True((await local.GetFromJsonAsync<JsonElement>(Access)).GetProperty("canModerate").GetBoolean());
        Assert.Equal(HttpStatusCode.Forbidden, (await DecideAsync(owner, report, "hide")).StatusCode);
        Assert.Equal(HttpStatusCode.Unauthorized, (await DecideAsync(fixture.Client, report, "hide")).StatusCode);
        Assert.Equal(HttpStatusCode.BadRequest, (await local.GetAsync($"{Reports}?cursor={another}")).StatusCode);
        foreach (var id in new[] { outside, another, Guid.NewGuid() })
        {
            Assert.Equal(HttpStatusCode.NotFound, (await DecideAsync(local, id, "hide")).StatusCode);
            Assert.Equal(HttpStatusCode.NotFound, (await local.GetAsync(Decision(id))).StatusCode);
        }

        Assert.Equal(HttpStatusCode.NotFound, (await global.GetAsync(Decision(another))).StatusCode);
        Assert.Equal(HttpStatusCode.NoContent, (await DecideAsync(global, another, "dismiss")).StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, (await local.GetAsync(Decision(another))).StatusCode);
        Assert.Equal(HttpStatusCode.NoContent, (await DecideAsync(local, report, "hide")).StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, (await owner.GetAsync($"/api/posts/{post}")).StatusCode);
        Assert.Equal(HttpStatusCode.OK, (await local.GetAsync(Decision(report))).StatusCode);
        Assert.Equal(HttpStatusCode.NoContent, (await DecideAsync(global, report, "hide")).StatusCode);
        Assert.Equal(HttpStatusCode.OK, (await owner.GetAsync($"/api/posts/{foreign}")).StatusCode);

        Config[key] = null;
        Assert.False((await local.GetFromJsonAsync<JsonElement>(Access)).GetProperty("canModerate").GetBoolean());
        Assert.Equal(HttpStatusCode.Forbidden, (await local.GetAsync(Reports)).StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden, (await local.GetAsync(Decision(report))).StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden, (await DecideAsync(local, report, "hide")).StatusCode);
        Config[Moderator] = null;
    }

    [Fact]
    public async Task LocalPaginationSkipsEntireBatchesOfUnrelatedReportsWithoutLosingCursor()
    {
        using var owner = fixture.CreateClient();
        using var local = fixture.CreateClient();
        await LoginAsync(owner);
        var id = await LoginAsync(local);
        var club = await CreateAsync(owner, "/api/communities", new { name = "Постранично", rules = "Правила" });
        var post = await CreateAsync(owner, "/api/posts", new { communityId = club, text = "Внутри" });
        var solo = await CreateAsync(owner, "/api/posts", new { communityId = (Guid?)null, text = "Снаружи" });
        Config[$"Communities:ModeratorIds:{club}:0"] = id.ToString();
        await ExecuteAsync($"""
            INSERT INTO moderation.reports (id, reporter_id, target_type, target_id, post_id, reason, status, created_at)
            SELECT gen_random_uuid(), gen_random_uuid(), 'post', target, target, 'spam', 'pending', now() + n * interval '1 second'
            FROM (SELECT n, CASE WHEN n > 100 AND n % 2 = 1 THEN '{post}'::uuid ELSE '{solo}'::uuid END AS target
                  FROM generate_series(1,142) AS n) AS batch;
            """);
        // Ранее выданная жалоба исчезает из полномочий, но курсор основной группы остаётся доступен.
        var extra = await CreateAsync(owner, "/api/communities", new { name = "Временно", rules = "Правила" });
        var extraPost = await CreateAsync(owner, "/api/posts", new { communityId = extra, text = "Отозвано" });
        var extraReport = await IdAsync(await SubmitAsync(owner, "post", extraPost));
        var key = $"Communities:ModeratorIds:{extra}:0";
        Config[key] = id.ToString();
        var wider = await local.GetFromJsonAsync<JsonElement>(Reports);
        Assert.Equal(extraReport, wider.GetProperty("items")[0].GetProperty("id").GetGuid());
        var retained = wider.GetProperty("nextCursor").GetGuid();
        var originalVersion = wider.GetProperty("scopeVersion").GetString();
        Assert.False(string.IsNullOrWhiteSpace(originalVersion));
        Assert.DoesNotContain(extra.ToString(), originalVersion);
        Config[key] = null;
        var continued = await local.GetFromJsonAsync<JsonElement>($"{Reports}?cursor={retained}");
        var version = continued.GetProperty("scopeVersion").GetString();
        Assert.NotEqual(originalVersion, version);
        Assert.Equal(2, continued.GetProperty("items").GetArrayLength());

        var first = await local.GetFromJsonAsync<JsonElement>(Reports);
        Assert.Equal(version, first.GetProperty("scopeVersion").GetString());
        var cursor = first.GetProperty("nextCursor").GetGuid();
        var second = await local.GetFromJsonAsync<JsonElement>($"{Reports}?cursor={cursor}");
        var start = first.GetProperty("items").EnumerateArray().ToArray();
        Assert.Equal(20, start.Length);
        Assert.Equal(cursor, start[^1].GetProperty("id").GetGuid());
        var last = Assert.Single(second.GetProperty("items").EnumerateArray());
        var all = start.Append(last).ToArray();
        Assert.All(all, row => Assert.Equal(post, row.GetProperty("postId").GetGuid()));
        Assert.Equal(21, all.Select(row => row.GetProperty("id").GetGuid()).Distinct().Count());
        Assert.Equal(JsonValueKind.Null, second.GetProperty("nextCursor").ValueKind);
    }

    [Fact]
    public async Task DismissalChecksSessionAndInputAndAllowsNewReportWithSeparateHistory()
    {
        using var user = fixture.CreateClient();
        var id = await LoginAsync(user);
        Config[Moderator] = id.ToString();
        var post = await CreateAsync(user, "/api/posts", new { communityId = (Guid?)null, text = "ТекстРешения" });
        var report = await IdAsync(await SubmitAsync(user, "post", post));
        Assert.Equal(HttpStatusCode.BadRequest, (await user.GetAsync($"{Reports}/invalid/decision")).StatusCode);
        Assert.Equal(HttpStatusCode.BadRequest,
            (await user.PutAsJsonAsync($"{Reports}/invalid/decision", new { action = "dismiss" })).StatusCode);
        user.DefaultRequestHeaders.Remove(Expected);
        Assert.Equal(HttpStatusCode.BadRequest, (await DecideAsync(user, report, "hide")).StatusCode);
        user.DefaultRequestHeaders.Add(Expected, Guid.NewGuid().ToString());
        var mismatch = await DecideAsync(user, report, "hide");
        Assert.Equal(HttpStatusCode.Conflict, mismatch.StatusCode);
        Assert.Contains("account_changed", await mismatch.Content.ReadAsStringAsync());
        Assert.Equal(HttpStatusCode.Conflict, (await user.GetAsync(Decision(report))).StatusCode);
        user.DefaultRequestHeaders.Remove(Expected);
        user.DefaultRequestHeaders.Add(Expected, id.ToString());
        fixture.Telemetry.Clear();
        Assert.Equal(HttpStatusCode.BadRequest, (await DecideAsync(user, report, "BadAction")).StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, (await user.GetAsync(Decision(report))).StatusCode);
        using var result = await DecideAsync(user, report, "dismiss");
        Assert.True(result.Headers.CacheControl?.NoStore);
        Assert.Equal(HttpStatusCode.NoContent, result.StatusCode);
        Assert.Equal(HttpStatusCode.NoContent, (await DecideAsync(user, report, "dismiss")).StatusCode);
        var conflict = await DecideAsync(user, report, "hide");
        Assert.Equal(HttpStatusCode.Conflict, conflict.StatusCode);
        Assert.Contains("decision_conflict", await conflict.Content.ReadAsStringAsync());
        var record = await user.GetFromJsonAsync<JsonElement>(Decision(report));
        Assert.Equal(report, record.GetProperty("reportId").GetGuid());
        Assert.Equal(post, record.GetProperty("targetId").GetGuid());
        Assert.Equal("post", record.GetProperty("targetType").GetString());
        Assert.Equal(id, record.GetProperty("moderatorId").GetGuid());
        Assert.Equal("dismiss", record.GetProperty("action").GetString());
        Assert.True(record.GetProperty("applied").GetBoolean());
        Assert.Equal(TimeSpan.Zero, record.GetProperty("decidedAt").GetDateTimeOffset().Offset);
        Assert.False(record.TryGetProperty("reporterId", out _));
        fixture.Telemetry.AssertOperations("moderation.decide", "rejected/invalid_input", "success", "success", "rejected/decision_conflict");
        fixture.Telemetry.AssertOperations("moderation.decision", "rejected/not_found", "success");
        Assert.Single(fixture.Telemetry.Logs, log => log.Id.Name == "DecisionApplied");
        fixture.Telemetry.AssertNoLeaks("ТекстРешения", "BadAction", post.ToString(), report.ToString(), id.ToString());
        Assert.Equal(HttpStatusCode.OK, (await user.GetAsync($"/api/posts/{post}")).StatusCode);
        var fresh = await SubmitAsync(user, "post", post);
        Assert.Equal(HttpStatusCode.Created, fresh.StatusCode);
        Assert.NotEqual(report, await IdAsync(fresh));
        Config[Moderator] = null;
    }

    [Fact]
    public async Task HidingCommentKeepsAllowedRepliesInThreadAndLocalScopeFollowsParentPost()
    {
        using var owner = fixture.CreateClient();
        using var local = fixture.CreateClient();
        await LoginAsync(owner);
        var moderator = await LoginAsync(local);
        var club = await CreateAsync(owner, "/api/communities", new { name = "Разговор", rules = "Правила" });
        var post = await CreateAsync(owner, "/api/posts", new { communityId = club, text = "Заметка" });
        var path = $"/api/posts/{post}/comments";
        var root = await CreateAsync(owner, path, new { text = "SecretModeratedText" });
        var reply = await CreateAsync(owner, path, new { text = "Оставить", parentId = root });
        var report = await IdAsync(await SubmitAsync(owner, "comment", root));
        Config[$"Communities:ModeratorIds:{club}:0"] = moderator.ToString();
        var queue = await local.GetFromJsonAsync<JsonElement>(Reports);
        Assert.Equal(report, Assert.Single(queue.GetProperty("items").EnumerateArray()).GetProperty("id").GetGuid());
        fixture.Telemetry.Clear();
        var attempts = await Task.WhenAll(Enumerable.Range(0, 5).Select(_ => DecideAsync(local, report, "hide")));
        Assert.All(attempts, result => Assert.Equal(HttpStatusCode.NoContent, result.StatusCode));
        Assert.Single(fixture.Telemetry.Logs, log => log.Id.Name == "DecisionApplied");
        Assert.Single(fixture.Telemetry.Logs, log => log.Id.Name == "CommentDeleted");
        var thread = await fixture.Client.GetFromJsonAsync<JsonElement>(path);
        Assert.DoesNotContain("SecretModeratedText", thread.GetRawText());
        Assert.Equal("DeletedByModerator", thread[0].GetProperty("status").GetString());
        Assert.Equal(reply, thread[1].GetProperty("id").GetGuid());
        Assert.Equal("Оставить", thread[1].GetProperty("text").GetString());
        Assert.DoesNotContain("SecretModeratedText", await owner.GetStringAsync($"{path}/{root}"));
        Assert.DoesNotContain("SecretModeratedText", await owner.GetStringAsync($"{path}/page"));
        Assert.Empty((await local.GetFromJsonAsync<JsonElement>(Reports)).GetProperty("items").EnumerateArray());
        var decision = await local.GetFromJsonAsync<JsonElement>(Decision(report));
        Assert.Equal("comment", decision.GetProperty("targetType").GetString());
        Assert.Equal(root, decision.GetProperty("targetId").GetGuid());
    }

    [Fact]
    public async Task InterruptedHideIsResumableByAnotherModeratorWithoutLosingInitiatorOrLeakingContent()
    {
        using var author = fixture.CreateClient();
        using var second = fixture.CreateClient();
        var firstId = await LoginAsync(author);
        var secondId = await LoginAsync(second);
        Config[Moderator] = firstId.ToString();
        var club = await CreateAsync(author, "/api/communities", new { name = "Проверка повтора", rules = "Правила" });
        var post = await CreateAsync(author, "/api/posts", new { communityId = club, text = "PostHiddenMarker" });
        foreach (var list in new[] { "/api/feed/hot", "/api/feed/fresh", $"/api/posts/author/{firstId}" })
            Assert.Contains("PostHiddenMarker", await fixture.Client.GetStringAsync(list));
        var report = await IdAsync(await SubmitAsync(author, "post", post));
        await ExecuteAsync("REVOKE UPDATE (is_hidden) ON posts.posts FROM imageboard_api");
        try
        {
            fixture.Telemetry.Clear();
            using var failure = await DecideAsync(author, report, "hide");
            Assert.Equal(HttpStatusCode.InternalServerError, failure.StatusCode);
            Assert.True(failure.Headers.CacheControl?.NoStore);
            fixture.Telemetry.AssertOperations("moderation.decide", "incomplete");
            fixture.Telemetry.AssertOperations("posts.hide", "incomplete");
            Assert.Single(fixture.Telemetry.Logs, log => log.Id.Name == "RequestFailed");
            Assert.DoesNotContain(fixture.Telemetry.Logs, log => log.Id.Name == "DecisionApplied");
            fixture.Telemetry.AssertNoLeaks("permission denied", "PostHiddenMarker", "db.query.text", report.ToString());
        }
        finally
        {
            await ExecuteAsync("GRANT UPDATE (is_hidden) ON posts.posts TO imageboard_api");
        }

        Assert.Equal(HttpStatusCode.OK, (await author.GetAsync($"/api/posts/{post}")).StatusCode);
        var before = await author.GetFromJsonAsync<JsonElement>(Decision(report));
        Assert.False(before.GetProperty("applied").GetBoolean());
        Config[Moderator] = null;
        Config[$"Communities:ModeratorIds:{club}:0"] = secondId.ToString();
        var queue = await second.GetFromJsonAsync<JsonElement>(Reports);
        var pending = Assert.Single(queue.GetProperty("items").EnumerateArray());
        Assert.Equal("hide", pending.GetProperty("pendingAction").GetString());
        Assert.Equal(HttpStatusCode.Conflict, (await DecideAsync(second, report, "dismiss")).StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden, (await DecideAsync(author, report, "hide")).StatusCode);
        Assert.Equal(HttpStatusCode.NoContent, (await DecideAsync(second, report, "hide")).StatusCode);
        var after = await second.GetFromJsonAsync<JsonElement>(Decision(report));
        Assert.Equal(firstId, after.GetProperty("moderatorId").GetGuid());
        Assert.Equal(before.GetProperty("decidedAt").GetDateTimeOffset(), after.GetProperty("decidedAt").GetDateTimeOffset());
        Assert.True(after.GetProperty("applied").GetBoolean());
        Assert.Equal(HttpStatusCode.NotFound, (await author.GetAsync($"/api/posts/{post}")).StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, (await fixture.Client.GetAsync($"/api/posts/{post}/comments/page")).StatusCode);
        foreach (var list in new[] { "/api/feed/hot", "/api/feed/fresh", $"/api/posts/author/{firstId}" })
            Assert.DoesNotContain("PostHiddenMarker", await fixture.Client.GetStringAsync(list));
        Config[Moderator] = null;
    }

    [Fact]
    public async Task FailedJournalInsertCannotHideOrClose()
    {
        using var moderator = fixture.CreateClient();
        Config[Moderator] = (await LoginAsync(moderator)).ToString();
        var post = await CreateAsync(moderator, "/api/posts", new { communityId = (Guid?)null, text = "Сбой журнала" });
        var report = await IdAsync(await SubmitAsync(moderator, "post", post));
        await ExecuteAsync("REVOKE INSERT ON moderation.decisions FROM imageboard_api");
        try
        {
            fixture.Telemetry.Clear();
            Assert.Equal(HttpStatusCode.InternalServerError, (await DecideAsync(moderator, report, "hide")).StatusCode);
            fixture.Telemetry.AssertOperations("moderation.decide", "incomplete");
            fixture.Telemetry.AssertOperations("posts.hide");
            Assert.DoesNotContain(fixture.Telemetry.Logs, log => log.Id.Name is "DecisionRecorded" or "DecisionApplied");
        }
        finally
        {
            await ExecuteAsync("GRANT INSERT ON moderation.decisions TO imageboard_api");
        }

        Assert.Equal(HttpStatusCode.OK, (await moderator.GetAsync($"/api/posts/{post}")).StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, (await moderator.GetAsync(Decision(report))).StatusCode);
        Assert.Equal(report, await IdAsync(await SubmitAsync(moderator, "post", post)));
        Config[Moderator] = null;
    }

    [Theory]
    [InlineData("dismiss", HttpStatusCode.Created)]
    [InlineData("hide", HttpStatusCode.NotFound)]
    public async Task CloseBetweenDuplicateInsertAndLookupRechecksTarget(string action, HttpStatusCode status)
    {
        var gate = new BeforeDuplicateLookup();
        await using var isolated = new IdentityPostgresFixture { Interceptors = [gate] };
        await isolated.InitializeAsync();
        using var user = isolated.CreateClient();
        var id = await LoginAsync(user);
        isolated.Services.GetRequiredService<IConfiguration>()[Moderator] = id.ToString();
        var post = await CreateAsync(user, "/api/posts", new { communityId = (Guid?)null, text = "Параллельная жалоба" });
        var first = await IdAsync(await SubmitAsync(user, "post", post));
        gate.Close = async () =>
        {
            using var decision = await DecideAsync(user, first, action);
            Assert.Equal(HttpStatusCode.NoContent, decision.StatusCode);
        };
        using var duplicate = await SubmitAsync(user, "post", post, "other");
        Assert.Null(gate.Close);
        Assert.Equal(status, duplicate.StatusCode);
        if (status == HttpStatusCode.Created) Assert.NotEqual(first, await IdAsync(duplicate));
    }

    private sealed class BeforeDuplicateLookup : DbCommandInterceptor
    {
        public Func<Task>? Close { get; set; }

        public override async ValueTask<InterceptionResult<DbDataReader>> ReaderExecutingAsync(DbCommand command,
            CommandEventData eventData, InterceptionResult<DbDataReader> result, CancellationToken cancellationToken = default)
        {
            if (Close is { } close && command.CommandText.Contains("moderation.reports", StringComparison.Ordinal))
            {
                Close = null;
                await close().WaitAsync(TimeSpan.FromSeconds(10), cancellationToken);
            }

            return result;
        }
    }

    [Fact]
    public async Task CommentDecisionStillErasesTextWhenParentWasHiddenFirst()
    {
        using var moderator = fixture.CreateClient();
        Config[Moderator] = (await LoginAsync(moderator)).ToString();
        var post = await CreateAsync(moderator, "/api/posts", new { communityId = (Guid?)null, text = "Родитель" });
        var path = $"/api/posts/{post}/comments";
        var comment = await CreateAsync(moderator, path, new { text = "Текст под скрытым постом" });
        var onPost = await IdAsync(await SubmitAsync(moderator, "post", post));
        var onComment = await IdAsync(await SubmitAsync(moderator, "comment", comment));
        Assert.Equal(HttpStatusCode.NoContent, (await DecideAsync(moderator, onPost, "hide")).StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, (await moderator.DeleteAsync($"{path}/{comment}")).StatusCode);
        Assert.Equal(HttpStatusCode.NoContent, (await DecideAsync(moderator, onComment, "hide")).StatusCode);
        // Имитируем восстановление родителя. Отдельное решение по реплике должно сохраниться.
        await ExecuteAsync($"UPDATE posts.posts SET is_hidden = false WHERE id = '{post}'");
        var restored = await fixture.Client.GetFromJsonAsync<JsonElement>($"{path}/{comment}");
        Assert.Equal("DeletedByModerator", restored.GetProperty("status").GetString());
        Assert.Equal("Комментарий удалён модератором", restored.GetProperty("text").GetString());
        Config[Moderator] = null;
    }

    [Fact]
    public async Task ConcurrentOppositeActionsHaveOneWinnerAndDoNotChangeEachOther()
    {
        using var left = fixture.CreateClient();
        using var right = fixture.CreateClient();
        var first = await LoginAsync(left);
        var second = await LoginAsync(right);
        Config[Moderator] = first.ToString();
        Config["Moderation:ModeratorIds:1"] = second.ToString();
        var post = await CreateAsync(left, "/api/posts", new { communityId = (Guid?)null, text = "Соревнование" });
        var report = await IdAsync(await SubmitAsync(left, "post", post));
        var results = await Task.WhenAll(DecideAsync(left, report, "dismiss"), DecideAsync(right, report, "hide"));
        Assert.Single(results, r => r.StatusCode == HttpStatusCode.NoContent);
        Assert.Single(results, r => r.StatusCode == HttpStatusCode.Conflict);
        var hidden = results[1].StatusCode == HttpStatusCode.NoContent;
        var record = await left.GetFromJsonAsync<JsonElement>(Decision(report));
        Assert.Equal(hidden ? "hide" : "dismiss", record.GetProperty("action").GetString());
        Assert.Equal(hidden ? second : first, record.GetProperty("moderatorId").GetGuid());
        Assert.Equal(hidden ? HttpStatusCode.NotFound : HttpStatusCode.OK, (await left.GetAsync($"/api/posts/{post}")).StatusCode);
        Config[Moderator] = null;
        Config["Moderation:ModeratorIds:1"] = null;
    }
}
