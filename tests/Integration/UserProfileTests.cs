using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using ImageBoard.Modules.Identity.Contracts;
using Microsoft.Extensions.DependencyInjection;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed class UserProfileTests(IdentityPostgresFixture fixture) : IClassFixture<IdentityPostgresFixture>
{
    private const string Password = "Sparrows over snow 27";

    [Fact]
    public async Task OwnerEditsProfileAndPublicReadersOnlySeePublicFields()
    {
        using var owner = fixture.CreateClient();
        using var visitor = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        var (userId, username) = await RegisterAsync(owner);
        var path = ProfilePath(userId);

        using var initial = await guest.GetAsync(path);
        await AssertProfileAsync(initial, userId, username, username, null);
        await SignInAsync(owner, username);
        var (_, visitorName) = await RegisterAsync(visitor);
        await SignInAsync(visitor, visitorName);

        var signals = fixture.Telemetry;
        signals.Clear();
        using var updated = await owner.PutAsJsonAsync(path, new { displayName = "  Читатель  ", bio = "  Заметки о книгах  " });
        await AssertProfileAsync(updated, userId, username, "Читатель", "Заметки о книгах");
        using var ownerRead = await owner.GetAsync(path);
        await AssertProfileAsync(ownerRead, userId, username, "Читатель", "Заметки о книгах");
        using var visitorRead = await visitor.GetAsync(path);
        await AssertProfileAsync(visitorRead, userId, username, "Читатель", "Заметки о книгах");
        using var guestRead = await guest.GetAsync(path);
        await AssertProfileAsync(guestRead, userId, username, "Читатель", "Заметки о книгах");

        using var reset = await owner.PutAsJsonAsync(path, new { displayName = "   ", bio = (string?)null });
        await AssertProfileAsync(reset, userId, username, username, null);
        using var afterReset = await guest.GetAsync(path);
        await AssertProfileAsync(afterReset, userId, username, username, null);
        signals.AssertOperations("users.profile.get", "success", "success", "success", "success");
        signals.AssertOperations("users.profile.update", "success", "success");
        signals.AssertOperations("identity.username", [.. Enumerable.Repeat("success", 6)]);
        Assert.Equal(2, signals.Logs.Count(l => l.Id.Id == 2001 && l.Id.Name == "ProfileUpdated"));
        signals.AssertNoLeaks(username, visitorName, "Читатель", "Заметки о книгах", "db.query.text");
    }

    [Theory]
    [InlineData(64, 500, HttpStatusCode.OK)]
    [InlineData(65, 500, HttpStatusCode.BadRequest)]
    [InlineData(64, 501, HttpStatusCode.BadRequest)]
    public async Task ProfileLengthLimitsAreIndependent(int nameLength, int bioLength, HttpStatusCode expected)
    {
        using var owner = fixture.CreateClient();
        var (userId, username) = await RegisterAsync(owner);
        await SignInAsync(owner, username);
        var displayName = new string('я', nameLength);
        var bio = new string('x', bioLength);
        using var response = await owner.PutAsJsonAsync(ProfilePath(userId), new { displayName, bio });
        Assert.Equal(expected, response.StatusCode);
        if (response.IsSuccessStatusCode)
            await AssertProfileAsync(response, userId, username, displayName, bio);
    }

    [Fact]
    public async Task UnauthorizedAndInvalidUpdatesPreserveTheProfile()
    {
        using var owner = fixture.CreateClient();
        using var visitor = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        var (userId, username) = await RegisterAsync(owner);
        var (_, visitorName) = await RegisterAsync(visitor);
        await SignInAsync(owner, username);
        await SignInAsync(visitor, visitorName);
        var path = ProfilePath(userId);
        var edit = new { displayName = "Изменённое имя", bio = "Изменённое описание" };

        using var initial = await owner.PutAsJsonAsync(path, new { displayName = "Читатель", bio = "Описание" });
        Assert.Equal(HttpStatusCode.OK, initial.StatusCode);
        using var anonymousUpdate = await guest.PutAsJsonAsync(path, edit);
        Assert.Equal(HttpStatusCode.Unauthorized, anonymousUpdate.StatusCode);
        using var foreignUpdate = await visitor.PutAsJsonAsync(path, edit);
        Assert.Equal(HttpStatusCode.Forbidden, foreignUpdate.StatusCode);
        using var tooLong = await owner.PutAsJsonAsync(path, new { displayName = new string('x', 65), bio = new string('x', 501) });
        Assert.Equal(HttpStatusCode.BadRequest, tooLong.StatusCode);
        using var missingField = await owner.PutAsJsonAsync(path, new { bio = "Описание" });
        Assert.Equal(HttpStatusCode.BadRequest, missingField.StatusCode);
        using var nullCharacter = await owner.PutAsJsonAsync(path, new { displayName = "Читатель", bio = "до\0после" });
        Assert.Equal(HttpStatusCode.BadRequest, nullCharacter.StatusCode);
        using var unchanged = await guest.GetAsync(path);
        await AssertProfileAsync(unchanged, userId, username, "Читатель", "Описание");
    }

    [Fact]
    public async Task DirectoryMeasuresOneLookupPerCallWithoutIdentifiers()
    {
        using var guest = fixture.CreateClient();
        var (userId, username) = await RegisterAsync(guest);
        var unknown = Guid.NewGuid();
        var signals = fixture.Telemetry;
        var before = signals.CollectApplicationMetrics();
        signals.Clear();
        using var found = await guest.GetAsync(ProfilePath(userId));
        using var missing = await guest.GetAsync(ProfilePath(unknown));
        Assert.Equal(HttpStatusCode.OK, found.StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, missing.StatusCode);

        using var scope = fixture.Services.CreateScope();
        var directory = scope.ServiceProvider.GetRequiredService<IAccountDirectory>();
        var names = await directory.GetUsernamesAsync([userId, unknown], default);
        Assert.Equal(username, Assert.Single(names).Value);

        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var command = new NpgsqlCommand("REVOKE SELECT ON identity.accounts FROM imageboard_api", db);
        await command.ExecuteNonQueryAsync();
        try
        {
            using var failed = await guest.GetAsync(ProfilePath(userId));
            Assert.Equal(HttpStatusCode.InternalServerError, failed.StatusCode);
        }
        finally
        {
            command.CommandText = "GRANT SELECT ON identity.accounts TO imageboard_api";
            await command.ExecuteNonQueryAsync();
        }

        string[] outcomes = ["success", "rejected/not_found", "incomplete"];
        signals.AssertOperations("identity.username", outcomes);
        signals.AssertOperations("users.profile.get", outcomes);
        signals.AssertOperations("identity.usernames", "success");
        var spans = signals.Spans.Where(s => s.DisplayName == "identity.username").ToArray();
        Assert.Equal(3, spans.Length);
        Assert.All(spans, span => Assert.Single(signals.Spans,
            parent => parent.DisplayName == "users.profile.get" && parent.SpanId == span.ParentSpanId));
        signals.AssertNoLeaks(username, userId.ToString(), unknown.ToString(), "db.query.text", "permission denied");

        var after = signals.CollectApplicationMetrics();
        foreach (var operation in new[] { "identity.username", "identity.usernames", "users.profile.get" })
        {
            foreach (var outcome in operation == "identity.usernames" ? new[] { "success" } : outcomes)
            {
                foreach (var name in new[] { "imageboard.operations", "imageboard.operation.duration" })
                {
                    bool Matches(TelemetryCapture.ExportedPoint point) => point.Name == name &&
                        Equals(point.Tags.GetValueOrDefault("operation"), operation) &&
                        Equals(point.Tags.GetValueOrDefault("outcome"), outcome.Split('/')[0]);
                    var current = Assert.Single(after, Matches);
                    var previous = before.SingleOrDefault(Matches);
                    Assert.Equal(1, current.Value - (previous?.Value ?? 0));
                    Assert.Equal(outcome.Contains('/') ? 3 : 2, current.Tags.Count);
                    if (outcome.Contains('/')) Assert.Equal("not_found", current.Tags["reason"]);
                    if (name.EndsWith(".duration", StringComparison.Ordinal))
                        Assert.True(current.HistogramSum > (previous?.HistogramSum ?? 0));
                }
            }
        }
    }

    [Fact]
    public async Task UnknownProfileReturnsNotFound()
    {
        fixture.Telemetry.Clear();
        using var guest = fixture.CreateClient();
        var path = ProfilePath(Guid.NewGuid());

        using var missing = await guest.GetAsync(path);
        Assert.Equal(HttpStatusCode.NotFound, missing.StatusCode);
        using var malformed = await guest.GetAsync("/api/users/not-a-uuid/profile");
        Assert.Equal(HttpStatusCode.NotFound, malformed.StatusCode);
        fixture.Telemetry.AssertOperations("users.profile.get", "rejected/not_found");
    }

    [Fact]
    public async Task ConcurrentFirstUpdatesPersistOneCompleteProfile()
    {
        using var owner = fixture.CreateClient();
        var (userId, username) = await RegisterAsync(owner);
        await SignInAsync(owner, username);
        var path = ProfilePath(userId);
        var first = owner.PutAsJsonAsync(path, new { displayName = "Первый", bio = "Описание первого" });
        var second = owner.PutAsJsonAsync(path, new { displayName = "Второй", bio = "Описание второго" });
        await Task.WhenAll(first, second);

        using var firstResponse = await first;
        using var secondResponse = await second;
        await AssertProfileAsync(firstResponse, userId, username, "Первый", "Описание первого");
        await AssertProfileAsync(secondResponse, userId, username, "Второй", "Описание второго");

        using var read = await owner.GetAsync(path);
        Assert.Equal(HttpStatusCode.OK, read.StatusCode);
        var saved = await read.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Contains((saved.GetProperty("displayName").GetString(), saved.GetProperty("bio").GetString()),
            new (string?, string?)[] { ("Первый", "Описание первого"), ("Второй", "Описание второго") });
    }

    private static string ProfilePath(Guid userId) => $"/api/users/{userId}/profile";

    private static async Task<(Guid UserId, string Username)> RegisterAsync(HttpClient client)
    {
        var username = $"User_{Guid.NewGuid():N}"[..24];
        using var response = await client.PostAsJsonAsync("/api/identity/accounts", new { username, password = Password });
        Assert.Equal(HttpStatusCode.Created, response.StatusCode);
        var body = await response.Content.ReadFromJsonAsync<JsonElement>();
        return (body.GetProperty("userId").GetGuid(), username);
    }

    private static async Task SignInAsync(HttpClient client, string username)
    {
        using var response = await client.PostAsJsonAsync("/api/identity/session", new { username, password = Password });
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
    }

    private static async Task AssertProfileAsync(HttpResponseMessage response, Guid userId,
        string username, string displayName, string? bio)
    {
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.True(response.Headers.CacheControl?.NoStore);
        Assert.False(response.Headers.Contains("Set-Cookie"));
        var body = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal(4, body.EnumerateObject().Count());
        Assert.Equal(userId, body.GetProperty("userId").GetGuid());
        Assert.Equal(username, body.GetProperty("username").GetString());
        Assert.Equal(displayName, body.GetProperty("displayName").GetString());
        Assert.Equal(bio, body.GetProperty("bio").GetString());
    }
}
