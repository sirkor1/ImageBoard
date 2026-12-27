using System.Net.Http.Json;
using System.Text.Json;
using Npgsql;
using Xunit;
using Xunit.Abstractions;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed class MembershipCostTests(IdentityPostgresFixture fixture, ITestOutputHelper output)
    : IClassFixture<IdentityPostgresFixture>
{
    [Fact]
    public async Task CompareIndexAndCompletePublishableResponses()
    {
        await using var db = new NpgsqlConnection(fixture.ConnectionString);
        await db.OpenAsync();
        // Собственный контейнер этой проверки. В обоих вариантах одинаковые таблицы.
        await using var seed = new NpgsqlCommand("""
            DROP INDEX IF EXISTS communities.ix_memberships_user_community;
            INSERT INTO communities.communities(id, name, normalized_name, rules)
            SELECT lpad(n::text, 32, '0')::uuid, 'Club ' || lpad(n::text, 5, '0'),
                'CLUB ' || lpad(n::text, 5, '0'), 'rules'
            FROM generate_series(1, 10000) n;
            INSERT INTO communities.memberships(community_id, user_id, role)
            SELECT c.id, lpad((n + 10000)::text, 32, '0')::uuid,
                CASE WHEN n = 1 THEN 'owner' ELSE 'member' END
            FROM communities.communities c CROSS JOIN generate_series(1, 10) n;
            """, db);
        await seed.ExecuteNonQueryAsync();

        using var empty = fixture.CreateClient();
        using var small = fixture.CreateClient();
        using var large = fixture.CreateClient();
        var profiles = new[] { (Client: empty, Size: 0), (Client: small, Size: 10), (Client: large, Size: 1000) };
        var users = new Dictionary<int, Guid>();
        foreach (var (client, size) in profiles)
        {
            var data = new { username = $"reader{size}", password = "Sparrows over snow 27" };
            using var registration = await client.PostAsJsonAsync("/api/identity/accounts", data);
            registration.EnsureSuccessStatusCode();
            using var session = await client.PostAsJsonAsync("/api/identity/session", data);
            session.EnsureSuccessStatusCode();
            var user = (await registration.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("userId").GetGuid();
            users.Add(size, user);
            await using var add = new NpgsqlCommand("""
                INSERT INTO communities.memberships(community_id, user_id, role)
                SELECT id, @user, 'member' FROM communities.communities ORDER BY normalized_name LIMIT @size
                """, db);
            add.Parameters.AddWithValue("user", user);
            add.Parameters.AddWithValue("size", size);
            Assert.Equal(size, await add.ExecuteNonQueryAsync());
        }

        seed.CommandText = "ANALYZE communities.communities; ANALYZE communities.memberships";
        await seed.ExecuteNonQueryAsync();
        foreach (var indexed in new[] { false, true })
        {
            if (indexed)
            {
                seed.CommandText = """
                    CREATE INDEX ix_memberships_user_community ON communities.memberships(user_id, community_id);
                    SELECT pg_relation_size('communities.ix_memberships_user_community');
                    """;
                output.WriteLine($"RECORD index bytes={await seed.ExecuteScalarAsync()}");
            }
            foreach (var (client, size) in profiles)
            {
                var bytes = await client.GetByteArrayAsync("/api/communities/publishable");
                using var json = JsonDocument.Parse(bytes);
                Assert.Equal(Enumerable.Range(1, size).Select(i => $"Club {i:D5}"),
                    json.RootElement.EnumerateArray().Select(c => c.GetProperty("name").GetString()));
                output.WriteLine($"RECORD indexed={indexed} size={size} bytes={bytes.Length}");
                await ExplainAsync(db, $"read-{size}", """
                    SELECT c.id, c.name FROM communities.memberships m
                    JOIN communities.communities c ON c.id = m.community_id
                    WHERE m.user_id = @user AND m.role IN ('owner', 'member')
                    ORDER BY c.normalized_name
                    """, users[size]);
            }
            // Откат каждой пары оставляет исходный логический набор.
            await using var transaction = await db.BeginTransactionAsync();
            await ExplainAsync(db, "join-1000", """
                INSERT INTO communities.memberships(community_id, user_id, role)
                SELECT id, @user, 'member' FROM communities.communities ORDER BY normalized_name LIMIT 1000
                ON CONFLICT (community_id, user_id) DO NOTHING
                """, users[0]);
            await ExplainAsync(db, "leave-1000",
                "DELETE FROM communities.removable_memberships WHERE user_id = @user", users[0]);
            await transaction.RollbackAsync();
        }
    }

    private async Task ExplainAsync(NpgsqlConnection db, string scenario, string sql, Guid user)
    {
        await using var command = new NpgsqlCommand("EXPLAIN (ANALYZE, BUFFERS) " + sql, db);
        command.Parameters.AddWithValue("user", user);
        output.WriteLine($"PLAN {scenario}");
        await using var reader = await command.ExecuteReaderAsync();
        while (await reader.ReadAsync())
        {
            var line = reader.GetString(0).Replace(user.ToString(), "<user>", StringComparison.OrdinalIgnoreCase);
            output.WriteLine("PLAN " + line);
            if (line.Contains("Execution Time:", StringComparison.Ordinal))
                output.WriteLine($"RECORD {scenario} {line}");
        }
    }
}
