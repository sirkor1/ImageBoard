using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

public sealed partial class PostTests
{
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
