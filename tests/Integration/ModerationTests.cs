using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed partial class ModerationTests(IdentityPostgresFixture fixture) : IClassFixture<IdentityPostgresFixture>
{
    private const string Reports = "/api/moderation/reports";
    private const string Access = "/api/moderation/access";
    private const string Expected = "X-Expected-User-Id";
    private const string Moderator = "Moderation:ModeratorIds:0";

    [Fact]
    public async Task RejectionsBeforeActionAreNotCached()
    {
        using var user = fixture.CreateClient();
        await LoginAsync(user);
        using var guest = await fixture.Client.GetAsync(Reports);
        using var malformed = await user.PostAsJsonAsync(Reports, new { targetType = "post", targetId = "bad", reason = "spam" });
        using var unsupported = await user.PostAsync(Reports, new StringContent("test"));
        Assert.Equal(HttpStatusCode.Unauthorized, guest.StatusCode);
        Assert.Equal(HttpStatusCode.BadRequest, malformed.StatusCode);
        Assert.Equal(HttpStatusCode.UnsupportedMediaType, unsupported.StatusCode);
        Assert.All(new[] { guest, malformed, unsupported }, response =>
            Assert.True(response.Headers.CacheControl?.NoStore, response.StatusCode.ToString()));
    }

    [Fact]
    public async Task OnlyAssignedModeratorsCanReadReportsAndOriginalReasonIsPreserved()
    {
        using var reader = fixture.CreateClient();
        using var moderator = fixture.CreateClient();
        var user = await LoginAsync(reader);
        var mod = await LoginAsync(moderator);
        var community = await CreateAsync(reader, "/api/communities", new { name = "Клуб", rules = "Правила" });
        var post = await CreateAsync(reader, "/api/posts", new { communityId = community, text = "СкрытыйМаркер" });
        var comment = await CreateAsync(reader, $"/api/posts/{post}/comments", new { text = "ТекстМаркер" });
        var config = fixture.Services.GetRequiredService<IConfiguration>();
        await ExecuteAsync("TRUNCATE moderation.reports, moderation.decisions");
        fixture.Telemetry.Clear();

        Assert.Equal(HttpStatusCode.Unauthorized, (await fixture.Client.GetAsync(Reports)).StatusCode);
        Assert.Equal(HttpStatusCode.Unauthorized, (await fixture.Client.GetAsync(Access)).StatusCode);
        Assert.Equal(HttpStatusCode.Unauthorized, (await SubmitAsync(fixture.Client, "post", post)).StatusCode);
        Assert.Equal(HttpStatusCode.Forbidden, (await reader.GetAsync(Reports)).StatusCode);
        Assert.False((await reader.GetFromJsonAsync<JsonElement>(Access)).GetProperty("canModerate").GetBoolean());
        config[Moderator] = mod.ToString();
        Assert.True((await moderator.GetFromJsonAsync<JsonElement>(Access)).GetProperty("canModerate").GetBoolean());
        var first = await SubmitAsync(reader, "comment", comment, "abuse");
        Assert.Equal(HttpStatusCode.Created, first.StatusCode);
        var id = await IdAsync(first);
        Assert.NotEqual(Guid.Empty, id);
        var again = await SubmitAsync(reader, "comment", comment);
        Assert.Equal(HttpStatusCode.OK, again.StatusCode);
        Assert.Equal(id, await IdAsync(again));
        Assert.NotEqual(id, await IdAsync(await SubmitAsync(moderator, "comment", comment)));
        var report = await SubmitAsync(reader, "post", post, "danger");
        Assert.Equal(HttpStatusCode.Created, report.StatusCode);

        using var queue = await moderator.GetAsync(Reports);
        Assert.Equal(HttpStatusCode.OK, queue.StatusCode);
        Assert.True(queue.Headers.CacheControl?.NoStore);
        var json = await queue.Content.ReadFromJsonAsync<JsonElement>();
        var items = json.GetProperty("items").EnumerateArray().ToArray();
        Assert.Equal(3, items.Length);
        var item = Assert.Single(items, row => row.GetProperty("id").GetGuid() == id);
        Assert.Equal("comment", item.GetProperty("targetType").GetString());
        Assert.Equal(comment, item.GetProperty("targetId").GetGuid());
        Assert.Equal(post, item.GetProperty("postId").GetGuid());
        Assert.Equal("abuse", item.GetProperty("reason").GetString());
        Assert.Equal("pending", item.GetProperty("status").GetString());
        Assert.Equal(JsonValueKind.Null, json.GetProperty("nextCursor").ValueKind);
        Assert.DoesNotContain(user.ToString(), json.GetRawText());
        Assert.DoesNotContain("reporter", json.GetRawText(), StringComparison.OrdinalIgnoreCase);
        config[Moderator] = null;
        Assert.Equal(HttpStatusCode.Forbidden, (await moderator.GetAsync(Reports)).StatusCode);
        fixture.Telemetry.AssertOperations("moderation.queue", "rejected/forbidden", "success", "rejected/forbidden");
        fixture.Telemetry.AssertOperations("moderation.submit", "success", "success", "success", "success");
        fixture.Telemetry.AssertOperations("moderation.access", "success", "success");
        Assert.Equal(3, fixture.Telemetry.Logs.Count(log => log.Id is { Id: 9001, Name: "ReportCreated" }));
        Assert.Single(fixture.Telemetry.Logs, log => log.Id is { Id: 9002, Name: "ReportRepeated" });
        Assert.Equal(2, fixture.Telemetry.Logs.Count(log => log.Id.Name == "ReportRejected" &&
            Equals(log.Fields["Reason"], "forbidden")));
        fixture.Telemetry.AssertNoLeaks("СкрытыйМаркер", "ТекстМаркер", user.ToString(), comment.ToString(), "db.query.text");
        Assert.Equal(HttpStatusCode.OK, (await reader.GetAsync($"/api/posts/{post}")).StatusCode);
        Assert.Equal(HttpStatusCode.OK, (await reader.GetAsync($"/api/posts/{post}/comments/{comment}")).StatusCode);
    }

    [Fact]
    public async Task ParallelReportsCreateOneRecordAndDoNotBypassVisibilityOnRetry()
    {
        using var user = fixture.CreateClient();
        await LoginAsync(user);
        var post = await CreateAsync(user, "/api/posts", new { communityId = (Guid?)null, text = "Запись" });
        var comment = await CreateAsync(user, $"/api/posts/{post}/comments", new { text = "Реплика" });
        var responses = await Task.WhenAll(Enumerable.Range(0, 8).Select(_ => SubmitAsync(user, "post", post)));
        Assert.Single(responses, response => response.StatusCode == HttpStatusCode.Created);
        Assert.Equal(7, responses.Count(r => r.StatusCode == HttpStatusCode.OK));
        Assert.Single((await Task.WhenAll(responses.Select(IdAsync))).Distinct());
        Assert.Equal(HttpStatusCode.NoContent, (await user.DeleteAsync($"/api/posts/{post}/comments/{comment}")).StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, (await SubmitAsync(user, "comment", comment)).StatusCode);
        var reply = await CreateAsync(user, $"/api/posts/{post}/comments", new { text = "Ещё одна" });
        await ExecuteAsync($"UPDATE posts.posts SET is_hidden = true WHERE id = '{post}'");
        fixture.Telemetry.Clear();
        Assert.Equal(HttpStatusCode.NotFound, (await SubmitAsync(user, "post", post)).StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, (await SubmitAsync(user, "comment", reply)).StatusCode);
        fixture.Telemetry.AssertOperations("moderation.submit", "rejected/not_found", "rejected/not_found");
    }

    [Fact]
    public async Task InputAndAccountAreCheckedAndDatabaseFailureIsMeasured()
    {
        using var user = fixture.CreateClient();
        await LoginAsync(user);
        var post = await CreateAsync(user, "/api/posts", new { communityId = (Guid?)null, text = "Пост" });
        fixture.Telemetry.Clear();
        Assert.Equal(HttpStatusCode.BadRequest, (await SubmitAsync(user, "post", post, "PrivateMarker")).StatusCode);
        Assert.Equal(HttpStatusCode.BadRequest, (await SubmitAsync(user, "topic", post)).StatusCode);
        Assert.Equal(HttpStatusCode.BadRequest, (await SubmitAsync(user, "post", Guid.Empty)).StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, (await SubmitAsync(user, "comment", Guid.NewGuid())).StatusCode);
        user.DefaultRequestHeaders.Remove(Expected);
        user.DefaultRequestHeaders.Add(Expected, Guid.NewGuid().ToString());
        Assert.Equal(HttpStatusCode.Conflict, (await SubmitAsync(user, "post", post)).StatusCode);
        Assert.Equal(HttpStatusCode.Conflict, (await user.GetAsync(Reports)).StatusCode);
        Assert.Equal(HttpStatusCode.Conflict, (await user.GetAsync(Access)).StatusCode);
        fixture.Telemetry.AssertOperations("moderation.submit", "rejected/invalid_input", "rejected/invalid_input",
            "rejected/invalid_input", "rejected/not_found", "rejected/account_changed");
        user.DefaultRequestHeaders.Add(Expected, Guid.NewGuid().ToString());
        Assert.Equal(HttpStatusCode.BadRequest, (await SubmitAsync(user, "post", post)).StatusCode);
        fixture.Telemetry.AssertNoLeaks("PrivateMarker", post.ToString());
        user.DefaultRequestHeaders.Remove(Expected);
        await ExecuteAsync("REVOKE INSERT ON moderation.reports FROM imageboard_api");
        try
        {
            fixture.Telemetry.Clear();
            using var failure = await SubmitAsync(user, "post", post);
            Assert.Equal(HttpStatusCode.InternalServerError, failure.StatusCode);
            Assert.True(failure.Headers.CacheControl?.NoStore);
            fixture.Telemetry.AssertOperations("moderation.submit", "incomplete");
            Assert.Single(fixture.Telemetry.Logs, log => log.Id.Name == "RequestFailed");
            fixture.Telemetry.AssertNoLeaks("permission denied", "INSERT INTO moderation", "db.query.text");
        }
        finally
        {
            await ExecuteAsync("GRANT INSERT ON moderation.reports TO imageboard_api");
        }
    }

    [Fact]
    public async Task QueueUsesStableBoundariesAndChecksPermissionOnEveryPage()
    {
        using var user = fixture.CreateClient();
        var id = await LoginAsync(user);
        var config = fixture.Services.GetRequiredService<IConfiguration>();
        config[Moderator] = id.ToString();
        await ExecuteAsync("TRUNCATE moderation.reports, moderation.decisions");
        var empty = await user.GetFromJsonAsync<JsonElement>(Reports);
        Assert.Empty(empty.GetProperty("items").EnumerateArray());
        Assert.Equal(JsonValueKind.Null, empty.GetProperty("nextCursor").ValueKind);
        await ExecuteAsync("""
            INSERT INTO moderation.reports (id, reporter_id, target_type, target_id, post_id, reason, status, created_at)
            SELECT gen_random_uuid(), gen_random_uuid(), 'post', target, target, 'other', 'pending', now()
            FROM (SELECT gen_random_uuid() target FROM generate_series(1,21)) t;
            """);
        var first = await user.GetFromJsonAsync<JsonElement>(Reports);
        var rows = first.GetProperty("items").EnumerateArray().Select(i => i.GetProperty("id").GetGuid()).ToArray();
        Assert.Equal(20, rows.Length);
        var cursor = first.GetProperty("nextCursor").GetGuid();
        var second = await user.GetFromJsonAsync<JsonElement>($"{Reports}?cursor={cursor}");
        var last = Assert.Single(second.GetProperty("items").EnumerateArray()).GetProperty("id").GetGuid();
        Assert.Equal(rows.Append(last).Order(), rows.Append(last));
        Assert.Equal(21, rows.Append(last).Distinct().Count());
        Assert.Equal(JsonValueKind.Null, second.GetProperty("nextCursor").ValueKind);
        foreach (var value in new[] { "", "bad", Guid.NewGuid().ToString(), $"{cursor}&cursor={cursor}" })
            Assert.Equal(HttpStatusCode.BadRequest, (await user.GetAsync($"{Reports}?cursor={value}")).StatusCode);
        config[Moderator] = null;
        Assert.Equal(HttpStatusCode.Forbidden, (await user.GetAsync($"{Reports}?cursor={cursor}")).StatusCode);
    }

    private static Task<HttpResponseMessage> SubmitAsync(HttpClient client, string targetType, Guid targetId, string reason = "spam") =>
        client.PostAsJsonAsync(Reports, new { targetType, targetId, reason });

    private static async Task<Guid> IdAsync(HttpResponseMessage response) =>
        (await response.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("id").GetGuid();

    private static async Task<Guid> CreateAsync(HttpClient client, string path, object payload)
    {
        using var response = await client.PostAsJsonAsync(path, payload);
        Assert.Equal(HttpStatusCode.Created, response.StatusCode);
        return await IdAsync(response);
    }

    private static async Task<Guid> LoginAsync(HttpClient client)
    {
        var credentials = new { username = $"User_{Guid.NewGuid():N}"[..24], password = "Sparrows over snow 27" };
        using var registered = await client.PostAsJsonAsync("/api/identity/accounts", credentials);
        var id = (await registered.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("userId").GetGuid();
        using var signedIn = await client.PostAsJsonAsync("/api/identity/session", credentials);
        Assert.Equal(HttpStatusCode.OK, signedIn.StatusCode);
        client.DefaultRequestHeaders.Add(Expected, id.ToString());
        return id;
    }

    private async Task ExecuteAsync(string sql)
    {
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var command = new NpgsqlCommand(sql, db);
        await command.ExecuteNonQueryAsync();
    }
}
