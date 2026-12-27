using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

public sealed partial class PostTests
{
    [Fact]
    public async Task TagPagesBindTopicAndSnapshotAndRecheckVisibility()
    {
        using var owner = fixture.CreateClient();
        using var guest = fixture.CreateClient();
        await SignInAsync(owner);
        var club = await CreateCommunityAsync(owner, $"Клуб {Guid.NewGuid()}");
        var key = "test" + Guid.NewGuid().ToString("N")[..15];
        var url = $"{Posts}/by-tag?tag={key}&limit=1";
        async Task<Guid> Publish(string tag, Guid? communityId = null)
        {
            using var response = await owner.PostAsJsonAsync(Posts, new { communityId, text = key, tags = new[] { tag } });
            return await ReadIdAsync(response);
        }
        await Publish(key + "longer");
        Guid[] ids = [await Publish(key), await Publish(key, club), await Publish(key)];
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var command = new NpgsqlCommand("UPDATE posts.posts SET published_at='2026-01-01' WHERE id = ANY(@ids)", db);
        command.Parameters.AddWithValue("ids", ids);
        Assert.Equal(3, await command.ExecuteNonQueryAsync());
        var ordered = ids.OrderDescending().ToArray();
        fixture.Telemetry.Clear();
        var all = await guest.GetFromJsonAsync<JsonElement>($"{Posts}/by-tag?tag=%23{key.ToUpperInvariant()}");
        Assert.Equal(ordered, all.GetProperty("items").EnumerateArray().Select(p => p.GetProperty("id").GetGuid()));
        var first = await owner.GetFromJsonAsync<JsonElement>(url);
        var cursor = first.GetProperty("nextCursor").GetString();
        Assert.NotEmpty(cursor!);
        Assert.Equal(ordered[0], Assert.Single(first.GetProperty("items").EnumerateArray()).GetProperty("id").GetGuid());
        foreach (var invalid in new[] { $"{Posts}/by-tag?tag=other&cursor={cursor}", $"/api/feed/fresh?cursor={cursor}",
            $"{url}&tag=x", $"{Posts}/by-tag", $"{Posts}/by-tag?tag=%21" })
            Assert.Equal(HttpStatusCode.BadRequest, (await guest.GetAsync(invalid)).StatusCode);

        var newer = await Publish(key);
        command.CommandText = "UPDATE posts.posts SET published_at='2025-01-01', is_hidden = id = @hide WHERE id = @hide OR id = @new";
        command.Parameters.AddWithValue("hide", ordered[1]);
        command.Parameters.AddWithValue("new", newer);
        Assert.Equal(2, await command.ExecuteNonQueryAsync());
        var second = await guest.GetFromJsonAsync<JsonElement>($"{url}&cursor={cursor}");
        Assert.Equal(ordered[2], Assert.Single(second.GetProperty("items").EnumerateArray()).GetProperty("id").GetGuid());
        Assert.Equal(JsonValueKind.Null, second.GetProperty("nextCursor").ValueKind);
        var empty = await guest.GetFromJsonAsync<JsonElement>($"{Posts}/by-tag?tag={key}none");
        Assert.Empty(empty.GetProperty("items").EnumerateArray());
        fixture.Telemetry.AssertNoLeaks(key, cursor!);
    }

    [Fact]
    public async Task TagsAreOrderedUniqueAndSharedByAllViews()
    {
        using var owner = fixture.CreateClient();
        var author = await SignInAsync(owner);
        var community = await CreateCommunityAsync(owner, $"Клуб {Guid.NewGuid()}");
        string[] tags = [" #КИНО ", "кино", "Научная - фантастика", "научная_фантастика", "Cafe\u0301"];
        var signals = fixture.Telemetry;
        signals.Clear();
        var ids = await Task.WhenAll(new Guid?[] { null, community }.Select(async communityId =>
        {
            using var response = await owner.PostAsJsonAsync(Posts, new { text = "#Другой", communityId, tags });
            return await ReadIdAsync(response);
        }));
        foreach (var id in ids)
            CheckTags(await owner.GetFromJsonAsync<JsonElement>($"{Posts}/{id}"));
        var profile = await owner.GetFromJsonAsync<JsonElement>($"{Posts}/author/{author}");
        Assert.Equal(2, profile.GetProperty("items").GetArrayLength());
        Assert.All(profile.GetProperty("items").EnumerateArray(), CheckTags);
        var group = await owner.GetFromJsonAsync<JsonElement>($"{Posts}/community/{community}");
        CheckTags(Assert.Single(group.GetProperty("items").EnumerateArray()));
        signals.AssertNoLeaks("фантастика", "Другой", "café");
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var duplicate = new NpgsqlCommand(
            "INSERT INTO posts.post_tags (post_id, tag_key, tag_order) VALUES (@id, 'кино', 4)", db);
        duplicate.Parameters.AddWithValue("id", ids[0]);
        Assert.Equal(PostgresErrorCodes.UniqueViolation,
            (await Assert.ThrowsAsync<PostgresException>(() => duplicate.ExecuteNonQueryAsync())).SqlState);

        static void CheckTags(JsonElement item) =>
            Assert.Equal(["кино", "научная-фантастика", "café"], item.GetProperty("tags").Deserialize<string[]>()!);
    }

    [Fact]
    public async Task InvalidTagFieldsNeverCreatePosts()
    {
        using var owner = fixture.CreateClient();
        await SignInAsync(owner);
        var before = await CountAsync();
        foreach (var tags in new object?[] { null, "cinema", new object?[] { null }, new[] { 1 },
            new[] { "" }, new[] { "-A" }, new[] { "A_" }, new[] { "##film" }, new[] { "a!" },
            new[] { new string('я', 33) }, Enumerable.Repeat("a", 6).ToArray() })
        {
            using var response = await owner.PostAsJsonAsync(Posts, new { text = Text, communityId = (Guid?)null, tags });
            Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
            var errors = (await response.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("errors");
            Assert.Contains(errors.EnumerateObject(), field => field.Name.Contains("tags", StringComparison.OrdinalIgnoreCase));
        }
        Assert.Equal(before, await CountAsync());
    }
}
