using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed class ModuleSchemaTests(IdentityPostgresFixture fixture) : IClassFixture<IdentityPostgresFixture>
{
    [Fact]
    public async Task CommentsIndexesCoverBothOrdersWithoutRedundantPrefix()
    {
        using var scope = fixture.Services.CreateScope();
        var model = ModuleDatabases.Resolve(scope.ServiceProvider, "comments").Model;
        var expected = new[]
        {
            "ix_comments_post_created:post_id,created_at,id",
            "ix_comments_post_parent_created:post_id,parent_id,created_at,id"
        };
        Assert.Equal(expected, model.GetEntityTypes().Single().GetIndexes()
            .Select(i => $"{i.GetDatabaseName()}:{string.Join(',', i.Properties.Select(p => p.GetColumnName()))}")
            .Order(StringComparer.Ordinal));

        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var command = new NpgsqlCommand("""
            SELECT array_agg(c.relname || ':' || array_to_string(ARRAY(
                SELECT pg_get_indexdef(c.oid, n, true) FROM generate_series(1, i.indnkeyatts) n ORDER BY n
            ), ',') ORDER BY c.relname COLLATE "C")
            FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
            WHERE i.indrelid = 'comments.comments'::regclass AND NOT i.indisunique
            """, connection);
        Assert.Equal(expected, Assert.IsType<string[]>(await command.ExecuteScalarAsync()));
    }
}
