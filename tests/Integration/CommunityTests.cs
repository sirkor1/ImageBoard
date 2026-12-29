using System.Diagnostics;
using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.Extensions.Logging;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed partial class CommunityTests(IdentityPostgresFixture fixture) : IClassFixture<IdentityPostgresFixture>
{
    private const string Path = "/api/communities";

    [Fact]
    public async Task ExpectedUserProtectsCommunityCreation()
    {
        const string header = "X-Expected-User-Id";
        using var client = fixture.CreateClient();
        var userId = await SignInAsync(client);
        var payload = new { name = $"PrivateMarker {Guid.NewGuid()}", rules = "Правила" };
        var before = await CountsAsync();
        var signals = fixture.Telemetry;
        using var previous = fixture.CreateClient();
        var other = (await SignInAsync(previous)).ToString();
        var session = await fixture.SessionIdAsync(userId);
        signals.Clear();
        client.DefaultRequestHeaders.Add(header, other);
        using var conflict = await client.PostAsJsonAsync(Path, payload);
        Assert.Equal(HttpStatusCode.Conflict, conflict.StatusCode);
        Assert.Equal("account_changed", (await conflict.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("code").GetString());
        Assert.Equal("account_changed", Assert.Single(signals.Logs, log => log.Id.Id == 1006).Fields["Reason"]);
        signals.AssertNoLeaks("PrivateMarker", other, userId.ToString(), session.ToString(), session.ToString("N"));
        foreach (var values in new[]
        {
            new[] { "invalid" }, new[] { Guid.Empty.ToString() },
            new[] { userId.ToString(), userId.ToString() }, new[] { userId.ToString(), "" }
        })
        {
            client.DefaultRequestHeaders.Remove(header);
            client.DefaultRequestHeaders.Add(header, values);
            using var invalid = await client.PostAsJsonAsync(Path, payload);
            Assert.Equal(HttpStatusCode.BadRequest, invalid.StatusCode);
        }
        Assert.Equal(before, await CountsAsync());
        Assert.Empty(Assert.Single(signals.Spans, s => s.DisplayName == "communities.create").Events);
        client.DefaultRequestHeaders.Remove(header);
        client.DefaultRequestHeaders.Add(header, userId.ToString());
        using var created = await client.PostAsJsonAsync(Path, payload);
        var id = await ReadIdAsync(created);
        Assert.Equal($"{Path}/{id}", created.Headers.Location?.AbsolutePath);
        await AssertOnlyOwnerAsync(id, userId);
        using var duplicate = await client.PostAsJsonAsync(Path, payload);
        Assert.Equal(HttpStatusCode.Conflict, duplicate.StatusCode);
        Assert.Equal("name_taken", (await duplicate.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("code").GetString());
        Assert.Equal((before.Communities + 1, before.Memberships + 1), await CountsAsync());
        signals.AssertOperations("communities.create", "rejected/account_changed", "success", "rejected/name_taken");
    }

    [Fact]
    public async Task IncomingTraceStateIsExcludedFromHttpApplicationAndDatabaseSpans()
    {
        var signals = fixture.Telemetry;
        signals.Clear();
        var traceId = ActivityTraceId.CreateRandom();
        using var request = new HttpRequestMessage(HttpMethod.Get, $"{Path}/{Guid.NewGuid()}");
        request.Headers.Add("traceparent", $"00-{traceId}-{ActivitySpanId.CreateRandom()}-01");
        request.Headers.Add("tracestate", "vendor=PrivateMarker");

        using var response = await fixture.Client.SendAsync(request);

        Assert.Equal(HttpStatusCode.NotFound, response.StatusCode);
        Assert.Single(signals.Spans, span => span.Kind == ActivityKind.Server);
        Assert.Single(signals.Spans, span => span.DisplayName == "communities.get");
        Assert.Single(signals.Spans, span => span.DisplayName == "postgresql.command");
        Assert.All(signals.Spans, span => Assert.Equal(traceId, span.TraceId));
        signals.AssertNoLeaks("PrivateMarker");
        Assert.All(signals.Spans, span => Assert.True(string.IsNullOrEmpty(span.TraceStateString)));
    }

    [Fact]
    public async Task DatabaseMetricsReachExporterWithoutConnectionDetails()
    {
        using var ready = await fixture.Client.GetAsync("/health/ready");
        Assert.Equal(HttpStatusCode.OK, ready.StatusCode);
        var commandsBefore = CommandCount(fixture.Telemetry.CollectDatabaseMetrics());
        using var response = await fixture.Client.GetAsync($"{Path}/{Guid.NewGuid()}");
        Assert.Equal(HttpStatusCode.NotFound, response.StatusCode);

        var points = fixture.Telemetry.CollectDatabaseMetrics();
        Assert.True(CommandCount(points) > commandsBefore);
        Assert.Contains(points, p => p.Name == "db.client.connection.count"
            && Equals(p.Tags.GetValueOrDefault("db.client.connection.state"), "idle") && p.Value > 0);
        Assert.All(points.SelectMany(p => p.Tags), tag =>
        {
            Assert.True((tag.Key, tag.Value) is ("db.system.name", "postgresql")
                or ("db.client.connection.state", "idle" or "used"), $"Unexpected database tag: {tag.Key}");
        });

        static long CommandCount(IEnumerable<TelemetryCapture.ExportedPoint> metrics) =>
            metrics.Where(p => p.Name == "db.client.operation.duration" && p.Unit == "s").Sum(p => p.Value);
    }

    [Fact]
    public async Task ConnectionMetricsSumPoolsWithoutExposingTheirNames()
    {
        using var ready = await fixture.Client.GetAsync("/health/ready");
        Assert.Equal(HttpStatusCode.OK, ready.StatusCode);
        var baseline = fixture.Telemetry.CollectDatabaseMetrics();
        var first = new NpgsqlDataSourceBuilder(fixture.ConnectionString) { Name = "PrivateMarkerA" };
        var second = new NpgsqlDataSourceBuilder(fixture.ConnectionString) { Name = "PrivateMarkerB" };
        first.ConnectionStringBuilder.MaxPoolSize = 3;
        second.ConnectionStringBuilder.MaxPoolSize = 5;
        await using var a = first.Build();
        await using var b = second.Build();
        await using var one = await a.OpenConnectionAsync();
        await using var two = await b.OpenConnectionAsync();
        await using var three = await b.OpenConnectionAsync();

        var busy = fixture.Telemetry.CollectDatabaseMetrics();
        Assert.Equal(Count(baseline, "used") + 3, Count(busy, "used"));
        Assert.Equal(Max(baseline) + 8, Max(busy));
        Assert.All(busy.Where(p => p.Name is "db.client.connection.count" or "db.client.connection.max"), p =>
        {
            Assert.Equal("ImageBoard.PostgreSQL", p.Meter);
            Assert.Equal("{connection}", p.Unit);
        });
        Assert.DoesNotContain(busy.SelectMany(p => p.Tags), tag => tag.Key == "db.client.connection.pool.name"
            || tag.Value?.ToString()?.Contains("PrivateMarker") == true);

        await two.CloseAsync();
        var released = fixture.Telemetry.CollectDatabaseMetrics();
        Assert.Equal(Count(baseline, "used") + 2, Count(released, "used"));
        Assert.Equal(Count(busy, "idle") + 1, Count(released, "idle"));
        Assert.Equal(Max(busy), Max(released));

        static long Count(TelemetryCapture.ExportedPoint[] metrics, string state) =>
            Assert.Single(metrics, p => p.Name == "db.client.connection.count"
                && Equals(p.Tags.GetValueOrDefault("db.client.connection.state"), state)).Value;
        static long Max(TelemetryCapture.ExportedPoint[] metrics) =>
            Assert.Single(metrics, p => p.Name == "db.client.connection.max").Value;
    }

    [Fact]
    public async Task ReadinessIsExcludedAndPostgresExceptionDetailsStayOutOfTelemetry()
    {
        var signals = fixture.Telemetry;
        signals.Clear();
        using var ready = await fixture.Client.GetAsync("/health/ready");
        Assert.Equal(HttpStatusCode.OK, ready.StatusCode);
        Assert.Empty(signals.Spans);

        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand("DO $$ BEGIN RAISE EXCEPTION 'PrivateMarker'; END $$", connection);
        var exception = await Assert.ThrowsAsync<PostgresException>(() => command.ExecuteNonQueryAsync());
        Assert.Equal("PrivateMarker", exception.MessageText);
        var span = Assert.Single(signals.Spans, s => s.DisplayName == "postgresql.command");
        Assert.Equal(ActivityStatusCode.Error, span.Status);
        Assert.Equal("P0001", span.GetTagItem("error.type"));
        Assert.Null(span.StatusDescription);
        signals.AssertNoLeaks("PrivateMarker", "Host=", "db.query.text", "db.npgsql.data_source");
    }

    [Fact]
    public async Task FailingSpanListenerAfterSavePreservesCreatedResponseAndMembership()
    {
        using var owner = fixture.CreateClient();
        var userId = await SignInAsync(owner);
        fixture.Telemetry.Clear();
        var calls = 0;
        using var listener = new ActivityListener
        {
            ShouldListenTo = source => source.Name == "ImageBoard",
            Sample = (ref ActivityCreationOptions<ActivityContext> _) => ActivitySamplingResult.AllDataAndRecorded,
            ActivityStopped = span =>
            {
                if (span.OperationName == "communities.create")
                {
                    calls++;
                    throw new InvalidOperationException("Trace listener failed");
                }
            }
        };
        ActivitySource.AddActivityListener(listener);

        using var created = await owner.PostAsJsonAsync(Path, new { name = "Клуб наблюдателей", rules = "Правила" });

        var id = await ReadIdAsync(created);
        Assert.Equal(1, calls);
        await AssertOnlyOwnerAsync(id, userId);
        fixture.Telemetry.AssertOperations("communities.create", "success");
        Assert.DoesNotContain(fixture.Telemetry.Logs, log => log.Level >= LogLevel.Error);
    }

    [Fact]
    public async Task CreationAssignsSessionOwnerAndReturnsPublicLocation()
    {
        using var owner = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        var userId = await SignInAsync(owner);
        const string rules = "Уважайте собеседников.\nПредупреждайте о спойлерах.";
        using var created = await owner.PostAsJsonAsync(Path, new
        {
            name = "  Книжный клуб  ", rules = $" {rules} ", userId = Guid.NewGuid(), role = "member"
        });

        var id = await ReadIdAsync(created);
        Assert.Equal($"{Path}/{id}", created.Headers.Location?.AbsolutePath);
        using var read = await guest.GetAsync(created.Headers.Location);
        Assert.Equal(HttpStatusCode.OK, read.StatusCode);
        Assert.False(read.Headers.Contains("Set-Cookie"));
        var body = await read.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal(3, body.EnumerateObject().Count());
        Assert.Equal(id, body.GetProperty("id").GetGuid());
        Assert.Equal("Книжный клуб", body.GetProperty("name").GetString());
        Assert.Equal(rules, body.GetProperty("rules").GetString());
        await AssertOnlyOwnerAsync(id, userId);
    }

    [Fact]
    public async Task MembershipInsertFailureRollsBackCommunityAndAllowsRetry()
    {
        using var owner = fixture.CreateClient();
        var userId = await SignInAsync(owner);
        var request = new { name = "Мастерская", rules = "Публикуйте свои работы." };
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = connection.CreateCommand();
        command.CommandText = "REVOKE INSERT ON communities.memberships FROM imageboard_api";
        await command.ExecuteNonQueryAsync();
        var signals = fixture.Telemetry;
        signals.Clear();
        ActivityTraceId failedTrace;
        try
        {
            using var failed = await owner.PostAsJsonAsync(Path, request);
            Assert.Equal(HttpStatusCode.InternalServerError, failed.StatusCode);
            Assert.Equal("application/problem+json", failed.Content.Headers.ContentType?.MediaType);
            signals.AssertOperations("communities.create", "incomplete");
            var operation = Assert.Single(signals.Spans, s => s.DisplayName == "communities.create");
            Assert.Equal("incomplete", operation.GetTagItem("imageboard.outcome"));
            Assert.Null(operation.GetTagItem("error.type"));
            Assert.Equal(ActivityStatusCode.Unset, operation.Status);
            var http = Assert.Single(signals.Spans, s => s.Kind == ActivityKind.Server);
            failedTrace = http.TraceId;
            Assert.NotEqual(default, failedTrace);
            Assert.Equal(failedTrace, operation.TraceId);
            Assert.Equal(http.SpanId, operation.ParentSpanId);
            Assert.Equal(ActivityStatusCode.Error, http.Status);
            const string type = "Microsoft.EntityFrameworkCore.DbUpdateException";
            Assert.Equal(type, http.GetTagItem("error.type"));
            var error = Assert.Single(http.Events, e => e.Name == "exception");
            Assert.Equal(new KeyValuePair<string, object?>("exception.type", type), Assert.Single(error.Tags));
            var log = Assert.Single(signals.Logs, l => l.Level == LogLevel.Error);
            Assert.Equal((4001, "RequestFailed", failedTrace), (log.Id.Id, log.Id.Name, log.TraceId));
            Assert.Null(log.Exception);
            Assert.Equal(type, log.Fields["ExceptionType"]);
            Assert.Contains("CommunityService.CreateAsync", Assert.IsType<string>(log.Fields["StackTrace"]));
            signals.AssertNoLeaks(request.name, request.rules, ".cs:", "permission denied", "Host=", "db.query.text");
            command.CommandText = "SELECT count(*) FROM communities.communities WHERE name = @name";
            command.Parameters.AddWithValue("name", request.name);
            Assert.Equal(0L, await command.ExecuteScalarAsync());
        }
        finally
        {
            command.CommandText = "GRANT INSERT ON communities.memberships TO imageboard_api";
            await command.ExecuteNonQueryAsync();
        }

        using var retry = await owner.PostAsJsonAsync(Path, request);
        await AssertOnlyOwnerAsync(await ReadIdAsync(retry), userId);
        signals.AssertOperations("communities.create", "incomplete", "success");
        var success = Assert.Single(signals.Spans, s => s.DisplayName == "communities.create"
            && Equals(s.GetTagItem("imageboard.outcome"), "success"));
        Assert.NotEqual(failedTrace, success.TraceId);
        Assert.Null(success.GetTagItem("error.type"));
    }

    [Fact]
    public async Task AnonymousOrInvalidRequestsLeaveBothTablesUnchanged()
    {
        fixture.Telemetry.Clear();
        using var client = fixture.CreateClient();
        var before = await CountsAsync();
        using var anonymous = await client.PostAsJsonAsync(Path, new { name = "Клуб", rules = "Правила" });
        Assert.Equal(HttpStatusCode.Unauthorized, anonymous.StatusCode);

        await SignInAsync(client);
        using var plainText = await client.PostAsync(Path, new StringContent("Клуб"));
        Assert.Equal(HttpStatusCode.UnsupportedMediaType, plainText.StatusCode);
        object[] invalid =
        [
            new { rules = "Правила" }, new { name = "Клуб" },
            new { name = " \t", rules = "Правила" }, new { name = "Клуб", rules = "\n " },
            new { name = "Клуб\nкино", rules = "Правила" },
            new { name = "Клуб\vкино", rules = "Правила" }, new { name = "Клуб\fкино", rules = "Правила" },
            new { name = "Кл\0уб", rules = "Правила" }, new { name = "Клуб", rules = "До\0после" },
            new { name = "Клуб", rules = "До\uFFFEпосле" },
            new { name = new string('я', 101), rules = "Правила" }, new { name = "Клуб", rules = new string('x', 4001) }
        ];
        foreach (var request in invalid)
        {
            using var response = await client.PostAsJsonAsync(Path, request);
            Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
            Assert.Equal("application/problem+json", response.Content.Headers.ContentType?.MediaType);
        }
        Assert.Equal(before, await CountsAsync());
        fixture.Telemetry.AssertOperations("communities.create");
    }

    [Fact]
    public async Task InvalidUnicodeInNameReturnsValidationErrorBeforeNormalization()
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var before = await CountsAsync();

        using var response = await client.PostAsJsonAsync(Path, new { name = "Клуб\uFFFE", rules = "Без рекламы." });

        Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
        var problem = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.True(problem.GetProperty("errors").GetProperty("Name").GetArrayLength() > 0);
        Assert.Equal(before, await CountsAsync());
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task InvisibleTextCannotReplaceRequiredContent(bool emptyName)
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var before = await CountsAsync();
        const string invisible = " \u200B\uFEFF ";
        using var response = await client.PostAsJsonAsync(Path, new
        {
            name = emptyName ? invisible : "Клуб",
            rules = emptyName ? "Правила" : invisible
        });

        Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
        Assert.Equal(before, await CountsAsync());
    }

    [Fact]
    public async Task MaximumLengthFieldsRoundTripWithoutTruncation()
    {
        using var client = fixture.CreateClient();
        await SignInAsync(client);
        var name = "📚".PadRight(100, 'я');
        var rules = "👩‍🎨".PadRight(4000, 'x');
        using var created = await client.PostAsJsonAsync(Path, new { name, rules });
        var id = await ReadIdAsync(created);
        var body = await client.GetFromJsonAsync<JsonElement>($"{Path}/{id}");
        Assert.Equal(name, body.GetProperty("name").GetString());
        Assert.Equal(rules, body.GetProperty("rules").GetString());
    }

    [Fact]
    public async Task ConcurrentEquivalentNamesAndRetryCreateOnlyOneCommunityAndMembership()
    {
        using var client = fixture.CreateClient();
        using var otherClient = fixture.CreateClient();
        var userId = await SignInAsync(client);
        var otherUserId = await SignInAsync(otherClient);
        var before = await CountsAsync();
        var request = new { name = "Кофейня", rules = "Без рекламы." };
        var otherRequest = new { name = "  КОФЕИ\u0306НЯ ", rules = "Другие правила." };
        var signals = fixture.Telemetry;
        signals.Clear();
        var responses = await Task.WhenAll(
            client.PostAsJsonAsync(Path, request),
            otherClient.PostAsJsonAsync(Path, otherRequest));
        using var first = responses[0];
        using var second = responses[1];
        var created = Assert.Single(responses, response => response.StatusCode == HttpStatusCode.Created);
        Assert.Single(responses, response => response.StatusCode == HttpStatusCode.Conflict);
        using var retry = created == first
            ? await client.PostAsJsonAsync(Path, request)
            : await otherClient.PostAsJsonAsync(Path, otherRequest);
        Assert.Equal(HttpStatusCode.Conflict, retry.StatusCode);
        Assert.Equal((before.Communities + 1, before.Memberships + 1), await CountsAsync());
        var id = await ReadIdAsync(created);
        await AssertOnlyOwnerAsync(id, created == first ? userId : otherUserId);
        var saved = await client.GetFromJsonAsync<JsonElement>($"{Path}/{id}");
        Assert.Equal(created == first ? request.rules : otherRequest.rules, saved.GetProperty("rules").GetString());
        signals.AssertOperations("communities.create", "success", "rejected/name_taken", "rejected/name_taken");
        signals.AssertOperations("communities.get", "success");
        var operations = signals.Spans.Where(s => s.DisplayName == "communities.create").ToArray();
        Assert.Equal(3, operations.Length);
        Assert.Equal(3, operations.Select(s => s.TraceId).Distinct().Count());
        Assert.DoesNotContain(signals.Logs, l => l.Level == LogLevel.Error);
        foreach (var operation in operations)
        {
            Assert.Equal("communities.membership_prepared", Assert.Single(operation.Events).Name);
            var http = Assert.Single(signals.Spans, s => s.Kind == ActivityKind.Server && s.TraceId == operation.TraceId);
            Assert.NotEqual(ActivityStatusCode.Error, http.Status);
            var log = Assert.Single(signals.Logs, l => l.TraceId == operation.TraceId && l.Id.Id is 1001 or 1002);
            Assert.Equal(LogLevel.Information, log.Level);
            Assert.Equal(log.Id.Name, log.Fields["event.name"]);
            Assert.Equal(log.Id.Id, log.Fields["event.id"]);
            if (Equals(http.GetTagItem("http.response.status_code"), 201))
            {
                Assert.Equal("success", operation.GetTagItem("imageboard.outcome"));
                Assert.Equal((1001, "CommunityCreated"), (log.Id.Id, log.Id.Name));
                Assert.Equal(id, log.Fields["CommunityId"]);
                Assert.Contains(id.ToString(), log.Message);
            }
            else
            {
                Assert.Equal(409, http.GetTagItem("http.response.status_code"));
                Assert.Equal("rejected", operation.GetTagItem("imageboard.outcome"));
                Assert.Equal("name_taken", operation.GetTagItem("imageboard.reason"));
                Assert.Equal((1002, "CommunityNameTaken"), (log.Id.Id, log.Id.Name));
                Assert.Equal("name_taken", log.Fields["Reason"]);
            }
        }

        var read = Assert.Single(signals.Spans, s => s.DisplayName == "communities.get");
        Assert.Single(signals.Spans, s => s.ParentSpanId == read.SpanId && s.DisplayName == "postgresql.command");
        signals.AssertNoLeaks(request.name, request.rules, otherRequest.rules, "db.query.text", "Host=", "23505:");
    }

    [Fact]
    public async Task UnknownAndMalformedIdsReturnNotFound()
    {
        fixture.Telemetry.Clear();
        using var guest = fixture.CreateClient();
        using var missing = await guest.GetAsync($"{Path}/{Guid.NewGuid()}");
        using var malformed = await guest.GetAsync($"{Path}/not-a-uuid");
        Assert.Equal(HttpStatusCode.NotFound, missing.StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, malformed.StatusCode);
        fixture.Telemetry.AssertOperations("communities.get", "rejected/not_found");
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

    private static async Task<Guid> ReadIdAsync(HttpResponseMessage response)
    {
        Assert.Equal(HttpStatusCode.Created, response.StatusCode);
        var property = Assert.Single((await response.Content.ReadFromJsonAsync<JsonElement>()).EnumerateObject());
        Assert.Equal("id", property.Name);
        var id = property.Value.GetGuid();
        Assert.NotEqual(Guid.Empty, id);
        return id;
    }

    private async Task AssertOnlyOwnerAsync(Guid id, Guid userId)
    {
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand(
            "SELECT user_id, role FROM communities.memberships WHERE community_id = @id", connection);
        command.Parameters.AddWithValue("id", id);
        await using var reader = await command.ExecuteReaderAsync();
        Assert.True(await reader.ReadAsync());
        Assert.Equal(userId, reader.GetGuid(0));
        Assert.Equal("owner", reader.GetString(1));
        Assert.False(await reader.ReadAsync());
    }

    private async Task<(long Communities, long Memberships)> CountsAsync()
    {
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand("""
            SELECT (SELECT count(*) FROM communities.communities), (SELECT count(*) FROM communities.memberships)
            """, connection);
        await using var reader = await command.ExecuteReaderAsync();
        Assert.True(await reader.ReadAsync());
        return (reader.GetInt64(0), reader.GetInt64(1));
    }
}
