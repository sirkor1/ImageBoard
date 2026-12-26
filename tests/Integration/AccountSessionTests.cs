using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.Net.Http.Headers;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed class AccountSessionTests(IdentityPostgresFixture fixture) : IClassFixture<IdentityPostgresFixture>
{
    private const string SessionPath = "/api/identity/session";
    private const string Password = "Sparrows over snow 27";

    [Fact]
    public async Task LoginIdentifiesRegisteredUserAndLogoutRevokesOnlyCurrentSession()
    {
        using var browser = fixture.CreateClient();
        using var otherBrowser = fixture.CreateClient();
        using var replayClient = fixture.CreateClient(handleCookies: false);
        var (userId, username) = await RegisterAsync(browser);

        var signals = fixture.Telemetry;
        signals.Clear();
        using var login = await LoginAsync(browser, username.ToUpperInvariant());
        await AssertUserAsync(login, userId, username);
        var cookie = ReadCookie(login);
        Assert.True(cookie.HttpOnly);
        Assert.True(cookie.Secure);
        Assert.Equal(SameSiteMode.Strict, cookie.SameSite);

        using var otherLogin = await LoginAsync(otherBrowser, username);
        await AssertUserAsync(otherLogin, userId, username);
        using var current = await browser.GetAsync(SessionPath);
        await AssertUserAsync(current, userId, username);
        using var beforeLogout = await ReplayAsync(replayClient, cookie);
        await AssertUserAsync(beforeLogout, userId, username);

        using var logout = await browser.DeleteAsync(SessionPath);
        Assert.Equal(HttpStatusCode.NoContent, logout.StatusCode);
        Assert.Empty(ReadCookie(logout).Value.ToString());
        using var afterLogout = await browser.GetAsync(SessionPath);
        Assert.Equal(HttpStatusCode.Unauthorized, afterLogout.StatusCode);
        using var replayed = await ReplayAsync(replayClient, cookie);
        Assert.Equal(HttpStatusCode.Unauthorized, replayed.StatusCode);
        using var stillCurrent = await otherBrowser.GetAsync(SessionPath);
        await AssertUserAsync(stillCurrent, userId, username);
        signals.AssertOperations("identity.signin", "success", "success");
        signals.AssertOperations("identity.signout", "success");
        Assert.Equal(2, signals.Logs.Count(l => l.Id.Id == 3003 && l.Id.Name == "SignedIn"));
        Assert.Single(signals.Logs, l => l.Id.Id == 3005 && l.Id.Name == "SignedOut");
        signals.AssertNoLeaks(username, Password, cookie.Value.ToString(), "ImageBoard.Session", "db.query.text");
    }

    [Fact]
    public async Task InvalidCredentialsAndAnonymousRequestsDoNotOpenSession()
    {
        using var browser = fixture.CreateClient();
        var (_, username) = await RegisterAsync(browser);

        using var incorrect = await LoginAsync(browser, username, "An incorrect password 27");
        using var unknown = await LoginAsync(browser, $"unknown_{Guid.NewGuid():N}"[..26]);
        foreach (var response in new[] { incorrect, unknown })
        {
            Assert.Equal(HttpStatusCode.Unauthorized, response.StatusCode);
            Assert.False(response.Headers.Contains("Set-Cookie"));
            var problem = await response.Content.ReadFromJsonAsync<JsonElement>();
            Assert.Equal("Неверное имя пользователя или пароль.", problem.GetProperty("title").GetString());
        }

        using var current = await browser.GetAsync(SessionPath);
        Assert.Equal(HttpStatusCode.Unauthorized, current.StatusCode);
        using var logout = await browser.DeleteAsync(SessionPath);
        Assert.Equal(HttpStatusCode.Unauthorized, logout.StatusCode);
        using var form = new FormUrlEncodedContent(new Dictionary<string, string>
        {
            ["username"] = username,
            ["password"] = Password
        });
        using var unsupported = await browser.PostAsync(SessionPath, form);
        Assert.Equal(HttpStatusCode.UnsupportedMediaType, unsupported.StatusCode);
    }

    [Fact]
    public async Task ExpiredServerSessionRejectsOtherwiseValidCookie()
    {
        using var browser = fixture.CreateClient();
        var (userId, username) = await RegisterAsync(browser);
        using var login = await LoginAsync(browser, username);
        await AssertUserAsync(login, userId, username);

        await using var database = new NpgsqlConnection(fixture.ConnectionString);
        await database.OpenAsync();
        await using var expire = new NpgsqlCommand("""
            UPDATE identity.sessions SET expires_at = now() - interval '1 minute' WHERE account_id = @userId
            """, database);
        expire.Parameters.AddWithValue("userId", userId);
        Assert.Equal(1, await expire.ExecuteNonQueryAsync());

        using var current = await browser.GetAsync(SessionPath);
        Assert.Equal(HttpStatusCode.Unauthorized, current.StatusCode);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task LimitsPasswordChecksAcrossCaseVariants(bool accountExists)
    {
        using var browser = fixture.CreateClient();
        var (otherUserId, otherUsername) = await RegisterAsync(browser);
        var username = accountExists ? (await RegisterAsync(browser)).Username : $"unknown_{Guid.NewGuid():N}"[..26];
        const string incorrectPassword = "An incorrect password 27";
        var signals = fixture.Telemetry;
        signals.Clear();

        for (var attempt = 0; attempt < 15; attempt++)
        {
            using var invalid = await LoginAsync(browser, username, incorrectPassword);
            Assert.Equal(HttpStatusCode.Unauthorized, invalid.StatusCode);
        }

        var before = signals.CollectApplicationMetrics();
        using var throttled = await LoginAsync(browser, username.ToUpperInvariant());
        Assert.Equal(HttpStatusCode.TooManyRequests, throttled.StatusCode);
        Assert.False(throttled.Headers.Contains("Set-Cookie"));
        Assert.NotNull(throttled.Headers.RetryAfter?.Delta);
        Assert.InRange(throttled.Headers.RetryAfter!.Delta!.Value, TimeSpan.FromSeconds(1), TimeSpan.FromMinutes(1));
        signals.AssertOperations("identity.signin",
            [.. Enumerable.Repeat("rejected/invalid_credentials", 15), "rejected/rate_limited"]);
        var delay = Assert.Single(signals.Points, p => p.Name == "imageboard.identity.signin.retry_after");
        Assert.Equal("s", delay.Unit);
        Assert.Empty(delay.Tags);
        Assert.Equal(throttled.Headers.RetryAfter.Delta.Value.TotalSeconds, Math.Ceiling(delay.Value));
        AssertRateLimitExport(before, signals.CollectApplicationMetrics(), delay.Value);
        var limited = Assert.Single(signals.Logs, l => Equals(l.Fields.GetValueOrDefault("Reason"), "rate_limited"));
        Assert.Equal((3004, "SignInRejected"), (limited.Id.Id, limited.Id.Name));
        signals.AssertNoLeaks(username, incorrectPassword, Password);

        signals.Clear();
        using var listener = new FailingMetricListener("imageboard.identity.signin.retry_after");
        using var repeated = await LoginAsync(browser, username);
        Assert.Equal(1, listener.Calls);
        Assert.Equal(HttpStatusCode.TooManyRequests, repeated.StatusCode);
        Assert.NotNull(repeated.Headers.RetryAfter?.Delta);
        signals.AssertOperations("identity.signin", "rejected/rate_limited");

        using var otherLogin = await LoginAsync(browser, otherUsername);
        await AssertUserAsync(otherLogin, otherUserId, otherUsername);
    }

    [Fact]
    public async Task ExistingCookieDoesNotMakeLivenessOrUnknownRouteDependOnPostgres()
    {
        using var browser = fixture.CreateClient();
        var (userId, username) = await RegisterAsync(browser);
        using var login = await LoginAsync(browser, username);
        await AssertUserAsync(login, userId, username);
        using var beforeOutage = await browser.GetAsync(SessionPath);
        await AssertUserAsync(beforeOutage, userId, username);

        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        await fixture.PausePostgresAsync(timeout.Token);
        try
        {
            using var live = await browser.GetAsync("/health/live", timeout.Token);
            Assert.Equal(HttpStatusCode.OK, live.StatusCode);
            Assert.Equal("Healthy", await live.Content.ReadAsStringAsync(timeout.Token));
            using var missing = await browser.GetAsync("/missing", timeout.Token);
            Assert.Equal(HttpStatusCode.NotFound, missing.StatusCode);
        }
        finally
        {
            await fixture.ResumePostgresAsync();
        }
    }

    private static void AssertRateLimitExport(TelemetryCapture.ExportedPoint[] before,
        TelemetryCapture.ExportedPoint[] after, double delay)
    {
        const string retryAfter = "imageboard.identity.signin.retry_after";
        var counter = Increment("imageboard.operations", "{operation}");
        var duration = Increment("imageboard.operation.duration", "s");
        var retry = Increment(retryAfter, "s");

        Assert.Null(counter.HistogramSum);
        Assert.True(duration.HistogramSum > 0);
        Assert.Empty(retry.Tags);
        Assert.Equal(delay, Assert.IsType<double>(retry.HistogramSum), precision: 9);
        foreach (var point in new[] { counter, duration })
        {
            Assert.Equal(3, point.Tags.Count);
            Assert.Equal("identity.signin", point.Tags["operation"]);
            Assert.Equal("rejected", point.Tags["outcome"]);
            Assert.Equal("rate_limited", point.Tags["reason"]);
        }

        TelemetryCapture.ExportedPoint Increment(string name, string unit)
        {
            bool Matches(TelemetryCapture.ExportedPoint p) => p.Name == name
                && (name == retryAfter || Equals(p.Tags.GetValueOrDefault("reason"), "rate_limited"));
            var previous = before.SingleOrDefault(Matches);
            var current = Assert.Single(after, Matches);
            Assert.Equal(unit, current.Unit);
            var delta = current with
            {
                Value = current.Value - (previous?.Value ?? 0),
                HistogramSum = current.HistogramSum - (previous?.HistogramSum ?? 0)
            };
            Assert.Equal(1, delta.Value);
            return delta;
        }
    }

    private static async Task<(Guid UserId, string Username)> RegisterAsync(HttpClient client)
    {
        var username = $"Reader_{Guid.NewGuid():N}"[..24];
        using var response = await client.PostAsJsonAsync("/api/identity/accounts", new { username, password = Password });
        Assert.Equal(HttpStatusCode.Created, response.StatusCode);
        var body = await response.Content.ReadFromJsonAsync<JsonElement>();
        return (body.GetProperty("userId").GetGuid(), username);
    }

    private static Task<HttpResponseMessage> LoginAsync(HttpClient client, string username, string password = Password) =>
        client.PostAsJsonAsync(SessionPath, new { username, password });

    private static async Task<HttpResponseMessage> ReplayAsync(HttpClient client, SetCookieHeaderValue cookie)
    {
        using var request = new HttpRequestMessage(HttpMethod.Get, SessionPath);
        request.Headers.Add("Cookie", $"{cookie.Name}={cookie.Value}");
        return await client.SendAsync(request);
    }

    private static SetCookieHeaderValue ReadCookie(HttpResponseMessage response)
    {
        var cookie = SetCookieHeaderValue.Parse(Assert.Single(response.Headers.GetValues("Set-Cookie")));
        Assert.Equal("ImageBoard.Session", cookie.Name.ToString());
        return cookie;
    }

    private static async Task AssertUserAsync(HttpResponseMessage response, Guid userId, string username)
    {
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.True(response.Headers.CacheControl?.NoStore);
        var body = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal(2, body.EnumerateObject().Count());
        Assert.Equal(userId, body.GetProperty("userId").GetGuid());
        Assert.Equal(username, body.GetProperty("username").GetString());
    }
}
