using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using ImageBoard.Modules.Communities.Contracts;
using Microsoft.Extensions.DependencyInjection;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

public sealed partial class CommunityTests
{
    [Fact]
    public async Task MembershipChangesOnlySessionUsersPermissionInSelectedCommunity()
    {
        using var owner = fixture.CreateClient();
        using var reader = fixture.CreateClient();
        var ownerId = await SignInAsync(owner);
        var readerId = await SignInAsync(reader);
        var id = await CreateCommunityAsync(owner);
        var other = await CreateCommunityAsync(owner);
        var url = $"{Path}/{id}/membership";
        using var scope = fixture.Services.CreateScope();
        var permissions = scope.ServiceProvider.GetRequiredService<ICommunityPermissions>();
        var signals = fixture.Telemetry;
        signals.Clear();

        await AssertMembershipAsync(reader, url, "none", false);
        Assert.False(await permissions.CanPublishAsync(id, readerId, default));
        using var joined = await reader.PutAsJsonAsync(url, new { userId = ownerId, role = "owner" });
        Assert.Equal(HttpStatusCode.NoContent, joined.StatusCode);
        await AssertMembershipAsync(reader, url, "member", true);
        Assert.True(await permissions.CanPublishAsync(id, readerId, default));
        Assert.False(await permissions.CanPublishAsync(other, readerId, default));
        await AssertMembershipAsync(reader, $"{Path}/{other}/membership", "none", false);

        using var left = await reader.DeleteAsync($"{url}?userId={ownerId}");
        Assert.Equal(HttpStatusCode.NoContent, left.StatusCode);
        using var repeated = await reader.DeleteAsync(url);
        Assert.Equal(HttpStatusCode.NoContent, repeated.StatusCode);
        await AssertMembershipAsync(reader, url, "none", false);
        Assert.False(await permissions.CanPublishAsync(id, readerId, default));
        Assert.True(await permissions.CanPublishAsync(id, ownerId, default));
        await AssertOnlyOwnerAsync(id, ownerId);
        signals.AssertOperations("communities.membership.get", "success", "success", "success", "success");
        signals.AssertOperations("communities.join", "success");
        signals.AssertOperations("communities.leave", "success", "success");
        signals.AssertOperations("communities.can_publish", "rejected/not_member", "success", "rejected/not_member",
            "rejected/not_member", "success");
        Assert.Equal("CommunityLeft", Assert.Single(signals.Logs, log => log.Id.Id == 1004).Id.Name);
        signals.AssertNoLeaks(ownerId.ToString(), readerId.ToString(), "db.query.text", "Host=");
    }

    [Fact]
    public async Task LeavePreservesOtherMembersAndMembershipsInOtherCommunities()
    {
        using var owner = fixture.CreateClient();
        using var reader = fixture.CreateClient();
        using var neighbour = fixture.CreateClient();
        await SignInAsync(owner);
        var readerId = await SignInAsync(reader);
        var neighbourId = await SignInAsync(neighbour);
        var id = await CreateCommunityAsync(owner);
        var other = await CreateCommunityAsync(owner);
        var url = $"{Path}/{id}/membership";
        var otherUrl = $"{Path}/{other}/membership";
        using var joined = await reader.PutAsync(url, null);
        using var joinedOther = await reader.PutAsync(otherUrl, null);
        using var neighbourJoined = await neighbour.PutAsync(url, null);
        Assert.Equal(HttpStatusCode.NoContent, joined.StatusCode);
        Assert.Equal(HttpStatusCode.NoContent, joinedOther.StatusCode);
        Assert.Equal(HttpStatusCode.NoContent, neighbourJoined.StatusCode);
        await AssertMembershipAsync(reader, url, "member", true);

        using var scope = fixture.Services.CreateScope();
        var permissions = scope.ServiceProvider.GetRequiredService<ICommunityPermissions>();
        for (var attempt = 0; attempt < 2; attempt++)
        {
            using var left = await reader.DeleteAsync(url);
            Assert.Equal(HttpStatusCode.NoContent, left.StatusCode);
            await AssertMembershipAsync(reader, url, "none", false);
            await AssertMembershipAsync(neighbour, url, "member", true);
            await AssertMembershipAsync(reader, otherUrl, "member", true);
            Assert.False(await permissions.CanPublishAsync(id, readerId, default));
            Assert.True(await permissions.CanPublishAsync(id, neighbourId, default));
            Assert.True(await permissions.CanPublishAsync(other, readerId, default));
        }
    }

    [Fact]
    public async Task ConcurrentMembershipRequestsAndRetryAddOneMember()
    {
        using var owner = fixture.CreateClient();
        using var reader = fixture.CreateClient();
        await SignInAsync(owner);
        await SignInAsync(reader);
        var url = $"{Path}/{await CreateCommunityAsync(owner)}/membership";
        var before = await CountsAsync();
        fixture.Telemetry.Clear();

        var responses = await Task.WhenAll(reader.PutAsync(url, null), reader.PutAsync(url, null));
        using var first = responses[0];
        using var second = responses[1];
        using var retry = await reader.PutAsync(url, null);
        Assert.All(responses.Append(retry), response => Assert.Equal(HttpStatusCode.NoContent, response.StatusCode));
        Assert.Equal((before.Communities, before.Memberships + 1), await CountsAsync());
        await AssertMembershipAsync(reader, url, "member", true);
        fixture.Telemetry.AssertOperations("communities.join", "success", "success", "success");
        Assert.Equal("CommunityJoined", Assert.Single(fixture.Telemetry.Logs, log => log.Id.Id == 1003).Id.Name);
    }

    [Fact]
    public async Task OwnerKeepsRoleAndPublishingPermissionOnJoinAndRejectedLeave()
    {
        using var owner = fixture.CreateClient();
        var userId = await SignInAsync(owner);
        var id = await CreateCommunityAsync(owner);
        var url = $"{Path}/{id}/membership";
        fixture.Telemetry.Clear();
        using var joined = await owner.PutAsync(url, null);
        Assert.Equal(HttpStatusCode.NoContent, joined.StatusCode);
        using var left = await owner.DeleteAsync(url);
        Assert.Equal(HttpStatusCode.Conflict, left.StatusCode);
        Assert.Equal("application/problem+json", left.Content.Headers.ContentType?.MediaType);
        await AssertMembershipAsync(owner, url, "owner", true);
        await AssertOnlyOwnerAsync(id, userId);
        using var scope = fixture.Services.CreateScope();
        var permissions = scope.ServiceProvider.GetRequiredService<ICommunityPermissions>();
        Assert.True(await permissions.CanPublishAsync(id, userId, default));
        fixture.Telemetry.AssertOperations("communities.leave", "rejected/owner_cannot_leave");
        var rejection = Assert.Single(fixture.Telemetry.Logs, log => log.Id.Id == 1005);
        Assert.Equal("CommunityLeaveRejected", rejection.Id.Name);
        Assert.Equal("owner_cannot_leave", rejection.Fields["Reason"]);
        Assert.DoesNotContain(fixture.Telemetry.Logs, log => log.Id.Id is 1003 or 1004);
    }

    [Fact]
    public async Task MembershipRejectsGuestsAndMissingCommunitiesWithoutChanges()
    {
        using var owner = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        var userId = await SignInAsync(owner);
        var id = await CreateCommunityAsync(owner);
        var missing = Guid.NewGuid();
        var before = await CountsAsync();
        fixture.Telemetry.Clear();
        foreach (var method in new[] { HttpMethod.Get, HttpMethod.Put, HttpMethod.Delete })
        {
            using var anonymous = new HttpRequestMessage(method, $"{Path}/{id}/membership");
            using var unauthorized = await guest.SendAsync(anonymous);
            Assert.Equal(HttpStatusCode.Unauthorized, unauthorized.StatusCode);
            using var unknown = new HttpRequestMessage(method, $"{Path}/{missing}/membership");
            using var notFound = await owner.SendAsync(unknown);
            Assert.Equal(HttpStatusCode.NotFound, notFound.StatusCode);
        }
        using var scope = fixture.Services.CreateScope();
        var permissions = scope.ServiceProvider.GetRequiredService<ICommunityPermissions>();
        Assert.False(await permissions.CanPublishAsync(missing, userId, default));
        Assert.Equal(before, await CountsAsync());
        foreach (var operation in new[] { "membership.get", "join", "leave", "can_publish" })
        {
            fixture.Telemetry.AssertOperations($"communities.{operation}", "rejected/not_found");
        }
    }

    [Fact]
    public async Task FailedMembershipInsertDoesNotGrantPublishingOrLogSuccess()
    {
        using var owner = fixture.CreateClient();
        using var reader = fixture.CreateClient();
        await SignInAsync(owner);
        var userId = await SignInAsync(reader);
        var id = await CreateCommunityAsync(owner);
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = connection.CreateCommand();
        command.CommandText = "REVOKE INSERT ON communities.memberships FROM imageboard_api";
        await command.ExecuteNonQueryAsync();
        try
        {
            fixture.Telemetry.Clear();
            using var failed = await reader.PutAsync($"{Path}/{id}/membership", null);
            Assert.Equal(HttpStatusCode.InternalServerError, failed.StatusCode);
            Assert.Equal("application/problem+json", failed.Content.Headers.ContentType?.MediaType);
            fixture.Telemetry.AssertOperations("communities.join", "incomplete");
            Assert.DoesNotContain(fixture.Telemetry.Logs, log => log.Id.Id == 1003);
            Assert.Single(fixture.Telemetry.Logs, log => log.Id.Id == 4001);
            fixture.Telemetry.AssertNoLeaks(userId.ToString(), "permission denied", "db.query.text", "Host=");
            using var scope = fixture.Services.CreateScope();
            var permissions = scope.ServiceProvider.GetRequiredService<ICommunityPermissions>();
            Assert.False(await permissions.CanPublishAsync(id, userId, default));
        }
        finally
        {
            command.CommandText = "GRANT INSERT ON communities.memberships TO imageboard_api";
            await command.ExecuteNonQueryAsync();
        }
    }

    private static async Task<Guid> CreateCommunityAsync(HttpClient owner)
    {
        using var created = await owner.PostAsJsonAsync(Path, new { name = $"Клуб {Guid.NewGuid():N}", rules = "Правила" });
        return await ReadIdAsync(created);
    }

    private static async Task AssertMembershipAsync(HttpClient client, string url, string role, bool canPublish)
    {
        using var response = await client.GetAsync(url);
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.True(response.Headers.CacheControl?.NoStore);
        var json = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal(2, json.EnumerateObject().Count());
        Assert.Equal(role, json.GetProperty("role").GetString());
        Assert.Equal(canPublish, json.GetProperty("canPublish").GetBoolean());
    }
}
