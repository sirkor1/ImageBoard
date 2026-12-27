using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Modules.Voting.Contracts;
using Microsoft.Extensions.DependencyInjection;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed class RankingDataTests : IAsyncLifetime
{
    private readonly IdentityPostgresFixture fixture = new();
    public Task InitializeAsync() => fixture.InitializeAsync();
    public Task DisposeAsync() => fixture.DisposeAsync();

    [Fact]
    public async Task CandidatesKeepSnapshotAndReadOnlyOrderAndVisibilityColumns()
    {
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var command = new NpgsqlCommand("""
            INSERT INTO posts.posts (id, author_id, text, published_at, is_hidden)
            SELECT lpad(n::text, 32, '0')::uuid, gen_random_uuid(), 'МаркерПоста',
                   '2026-01-01T10:00:00.123456Z'::timestamptz
                       + CASE WHEN n = 1 THEN interval '1 microsecond' ELSE interval '0' END,
                   n = 5
            FROM generate_series(1, 5) n;
            REVOKE SELECT ON posts.posts FROM imageboard_api;
            GRANT SELECT (id, published_at, is_hidden, created_xid) ON posts.posts TO imageboard_api;
            """, db);
        await command.ExecuteNonQueryAsync();
        await using var pending = await db.BeginTransactionAsync();
        command.CommandText = """
            INSERT INTO posts.posts (id, author_id, text, published_at, is_hidden)
            VALUES (gen_random_uuid(), gen_random_uuid(), 'Поздний', '2025-12-31', false)
            """;
        await command.ExecuteNonQueryAsync();

        using var scope = fixture.Services.CreateScope();
        var posts = scope.ServiceProvider.GetRequiredService<IPublicPosts>();
        fixture.Telemetry.Clear();
        var first = await posts.ReadCandidatesAsync(2, null, default);
        var time = new DateTimeOffset(2026, 1, 1, 10, 0, 0, TimeSpan.Zero).AddTicks(1_234_560);
        Assert.Equal([new RankingCandidate(Id(1), time.AddTicks(10)), new RankingCandidate(Id(4), time)], first.Items);
        await pending.CommitAsync();
        var rest = await posts.ReadCandidatesAsync(1024, new(first.Snapshot, time, Id(4)), default);
        Assert.Equal(first.Snapshot, rest.Snapshot);
        Assert.Equal([new RankingCandidate(Id(3), time), new RankingCandidate(Id(2), time)], rest.Items);
        Assert.Equal(5, (await posts.ReadCandidatesAsync(1024, null, default)).Items.Count);
        fixture.Telemetry.AssertOperations("posts.candidates", "success", "success", "success");
        fixture.Telemetry.AssertNoLeaks(first.Snapshot, Id(4).ToString(), "МаркерПоста", "db.query.text");
    }

    [Fact]
    public async Task PreviewsRecheckPostsAndPublicReferencesAndMatchFreshCards()
    {
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var command = new NpgsqlCommand("""
            INSERT INTO identity.accounts (id, username, normalized_username, password_hash)
            VALUES (@author, 'Reader', 'READER', 'dummy');
            INSERT INTO communities.communities (id, name, normalized_name, rules)
            VALUES (@club, 'Club', 'CLUB', 'rules');
            INSERT INTO posts.posts (id, author_id, community_id, text, published_at, is_hidden)
            SELECT lpad(n::text, 32, '0')::uuid, @author, CASE WHEN n IN (2, 5) THEN @club END,
                   repeat('Я', 161), '2026-01-01', false
            FROM generate_series(1, 6) n;
            """, db);
        command.Parameters.AddWithValue("author", Guid.NewGuid());
        command.Parameters.AddWithValue("club", Guid.NewGuid());
        await command.ExecuteNonQueryAsync();
        using var scope = fixture.Services.CreateScope();
        var posts = scope.ServiceProvider.GetRequiredService<IPublicPosts>();
        Guid[] ids = [Id(5), Id(4), Id(3), Id(2), Id(1), Id(1), Guid.NewGuid()];
        fixture.Telemetry.Clear();
        var before = await posts.ReadPreviewsAsync(ids, default);
        Assert.Equal(5, before.Count);
        Assert.Equal("Reader", before[Id(1)].Author.DisplayName);

        command.CommandText = """
            UPDATE posts.posts SET is_hidden = true WHERE id = @hidden;
            UPDATE posts.posts SET author_id = gen_random_uuid() WHERE id = @missingAuthor;
            UPDATE posts.posts SET community_id = gen_random_uuid() WHERE id = @missingClub;
            INSERT INTO users.profiles (user_id, display_name) VALUES (@author, 'АвторМаркер');
            """;
        command.Parameters.AddWithValue("hidden", Id(3));
        command.Parameters.AddWithValue("missingAuthor", Id(4));
        command.Parameters.AddWithValue("missingClub", Id(5));
        await command.ExecuteNonQueryAsync();
        var cards = await posts.ReadPreviewsAsync(ids, default);
        Assert.Equal(2, cards.Count);
        Assert.Null(cards[Id(1)].Community);
        Assert.Equal("Club", cards[Id(2)].Community?.Name);
        Assert.Equal("АвторМаркер", cards[Id(1)].Author.DisplayName);
        Assert.Equal(new string('Я', 160), cards[Id(1)].Preview);
        var fresh = await posts.ReadLatestAsync(10, null, default);
        Assert.Equal(fresh.Items.Where(item => item.Id != Id(6)), new[] { cards[Id(2)], cards[Id(1)] });
        fixture.Telemetry.AssertOperations("posts.previews", "success", "success");
        fixture.Telemetry.AssertNoLeaks(Id(1).ToString(), "АвторМаркер", "Reader", "db.query.text");
    }

    [Fact]
    public async Task PostScoresReadOnlyRequestedPostTotalsWithoutPersonalVotesOrPostAccess()
    {
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var command = new NpgsqlCommand("""
            INSERT INTO voting.scores (kind, target_id, score) VALUES
                ('post', @first, 3000000000), ('comment', @first, 9), ('post', @second, -3),
                ('comment', @other, 2), ('post', gen_random_uuid(), 1);
            REVOKE SELECT ON voting.votes, posts.posts FROM imageboard_api;
            """, db);
        command.Parameters.AddWithValue("first", Id(1));
        command.Parameters.AddWithValue("second", Id(2));
        command.Parameters.AddWithValue("other", Id(3));
        await command.ExecuteNonQueryAsync();
        using var scope = fixture.Services.CreateScope();
        var scores = scope.ServiceProvider.GetRequiredService<IPostScores>();
        fixture.Telemetry.Clear();
        var result = await scores.ReadAsync([Id(1), Id(1), Id(2), Id(3), Id(4)], default);
        Assert.Equal(2, result.Count);
        Assert.Equal(3_000_000_000L, result[Id(1)]);
        Assert.Equal(-3L, result[Id(2)]);
        fixture.Telemetry.AssertOperations("voting.post_scores", "success");
        fixture.Telemetry.AssertNoLeaks(Id(1).ToString(), "db.query.text");
    }

    [Fact]
    public async Task EmptyReadsSucceedButCancellationAndFailuresPropagate()
    {
        using var scope = fixture.Services.CreateScope();
        var posts = scope.ServiceProvider.GetRequiredService<IPublicPosts>();
        var scores = scope.ServiceProvider.GetRequiredService<IPostScores>();
        Guid[] ids = [Guid.NewGuid()];
        fixture.Telemetry.Clear();
        Assert.Empty((await posts.ReadCandidatesAsync(1024, null, default)).Items);
        Assert.Empty(await posts.ReadPreviewsAsync(ids, default));
        Assert.Empty(await scores.ReadAsync(ids, default));

        var cancelled = new CancellationToken(canceled: true);
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => posts.ReadCandidatesAsync(1, null, cancelled));
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => posts.ReadPreviewsAsync(ids, cancelled));
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => scores.ReadAsync(ids, cancelled));

        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        await using var command = new NpgsqlCommand("REVOKE SELECT ON posts.posts, voting.scores FROM imageboard_api", db);
        await command.ExecuteNonQueryAsync();
        await Assert.ThrowsAsync<PostgresException>(() => posts.ReadCandidatesAsync(1, null, default));
        await Assert.ThrowsAsync<PostgresException>(() => posts.ReadPreviewsAsync(ids, default));
        await Assert.ThrowsAsync<PostgresException>(() => scores.ReadAsync(ids, default));
        foreach (var operation in new[] { "posts.candidates", "posts.previews", "voting.post_scores" })
            fixture.Telemetry.AssertOperations(operation, "success", "incomplete", "incomplete");
        fixture.Telemetry.AssertNoLeaks(ids[0].ToString(), "db.query.text");
    }

    private static Guid Id(int n) => Guid.Parse($"{n:D32}");
}
