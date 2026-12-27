using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Metadata;
using Microsoft.Extensions.DependencyInjection;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed class ModuleSchemaTests(IdentityPostgresFixture fixture) : IClassFixture<IdentityPostgresFixture>
{
    [Fact]
    public void EveryContextHasAnOwner()
    {
        using var scope = fixture.Services.CreateScope();
        var expected = Directory.GetFiles(AppContext.BaseDirectory, "ImageBoard.Modules.*.dll")
            .Select(System.Reflection.Assembly.LoadFrom)
            .SelectMany(a => a.GetTypes()).Where(t => !t.IsAbstract && t.IsSubclassOf(typeof(DbContext)));
        var actual = ModuleDatabases.Schemas.Select(s => ModuleDatabases.Resolve(scope.ServiceProvider, s).GetType());
        Assert.Equal(expected.OrderBy(t => t.FullName), actual.OrderBy(t => t.FullName));
    }

    [Theory]
    [MemberData(nameof(Owners))]
    public async Task GooseSchemaMatchesModuleEfModel(string schema)
    {
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await CheckAsync(connection, schema);
    }

    public static IEnumerable<object[]> Owners => ModuleDatabases.Schemas.Select(s => new object[] { s });

    [Fact]
    public async Task DatabaseExtensionsMustAllowInsertsFromTheModel()
    {
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var transaction = await connection.BeginTransactionAsync();
        await using var command = new NpgsqlCommand("""
            ALTER TABLE posts.posts ADD COLUMN optional_value text,
                ADD COLUMN supplied_value integer NOT NULL DEFAULT 0;
            CREATE INDEX ix_extra_post ON posts.posts(optional_value);
            """, connection);
        await command.ExecuteNonQueryAsync();
        await CheckAsync(connection, "posts");

        command.CommandText = "ALTER TABLE posts.posts ADD COLUMN required_value text NOT NULL";
        await command.ExecuteNonQueryAsync();
        var error = await Assert.ThrowsAnyAsync<Xunit.Sdk.XunitException>(() => CheckAsync(connection, "posts"));
        Assert.Contains("posts.posts.required_value", error.Message);
    }

    [Fact]
    public async Task ChangedOrderReportsTheIndex()
    {
        await using var connection = new NpgsqlConnection(fixture.ConnectionString);
        await connection.OpenAsync();
        await using var transaction = await connection.BeginTransactionAsync();
        await using var command = new NpgsqlCommand("""
            DROP INDEX posts.ix_posts_fresh;
            CREATE INDEX ix_posts_fresh ON posts.posts(published_at DESC, id ASC) WHERE NOT is_hidden;
            """, connection);
        await command.ExecuteNonQueryAsync();
        var error = await Assert.ThrowsAnyAsync<Xunit.Sdk.XunitException>(() => CheckAsync(connection, "posts"));
        Assert.Contains("posts.posts.ix_posts_fresh", error.Message);
    }

    private async Task CheckAsync(NpgsqlConnection connection, string schema)
    {
        using var scope = fixture.Services.CreateScope();
        var database = ModuleDatabases.Resolve(scope.ServiceProvider, schema);
        var model = database.GetService<IDesignTimeModel>().Model.GetRelationalModel();
        Assert.NotEmpty(model.Tables);
        foreach (var table in model.Tables)
        {
            Assert.Equal(schema, table.Schema);
            await CheckTableAsync(connection, table);
        }
    }

    private static async Task CheckTableAsync(NpgsqlConnection connection, ITable table)
    {
        var name = $"{table.Schema}.{table.Name}";
        await using var command = new NpgsqlCommand("""
            SELECT 'column', a.attname::text,
                   format_type(a.atttypid, a.atttypmod) ||
                   CASE WHEN a.attnotnull THEN ' NOT NULL' ELSE ' NULL' END ||
                   CASE WHEN a.attidentity <> '' THEN ' IDENTITY'
                        WHEN a.attgenerated <> '' THEN ' GENERATED'
                        WHEN a.atthasdef THEN ' DEFAULT ' || pg_get_expr(d.adbin, d.adrelid)
                        ELSE '' END,
                   a.attnotnull AND NOT a.atthasdef AND a.attidentity = '' AND a.attgenerated = '' AS requires_value
            FROM pg_attribute a
            LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
            WHERE a.attrelid = to_regclass(@name) AND a.attnum > 0 AND NOT a.attisdropped
            UNION ALL
            SELECT 'key', conname, pg_get_constraintdef(oid), false
            FROM pg_constraint
            WHERE conrelid = to_regclass(@name) AND contype IN ('p', 'u', 'f') AND convalidated
            UNION ALL
            SELECT 'index', c.relname,
                   CASE WHEN i.indisunique THEN 'UNIQUE ' ELSE '' END ||
                   array_to_string(ARRAY(
                       SELECT pg_get_indexdef(c.oid, n, true) ||
                              CASE WHEN (i.indoption[n-1] & 1) = 1 THEN ' DESC' ELSE '' END
                       FROM generate_series(1, i.indnkeyatts) n ORDER BY n
                   ), ', ') || COALESCE(' WHERE ' || pg_get_expr(i.indpred, i.indrelid, true), ''), false
            FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
            WHERE i.indrelid = to_regclass(@name) AND i.indisvalid AND i.indisready
            """, connection);
        command.Parameters.AddWithValue("name", name);
        var actual = new Dictionary<(string Kind, string Name), string>();
        await using var reader = await command.ExecuteReaderAsync();
        while (await reader.ReadAsync())
        {
            var member = reader.GetString(1);
            if (reader.GetBoolean(3))
                Assert.True(table.Columns.Any(c => c.Name == member),
                    $"{name}.{member} требует значения при вставке, но отсутствует в модели EF.");
            actual.Add((reader.GetString(0), member), reader.GetString(2));
        }
        Assert.True(actual.Count > 0, $"Не найдена таблица {name}");
        void Check(string kind, string obj, string expected)
        {
            actual.TryGetValue((kind, obj), out var value);
            Assert.True(expected == value, $"{name}.{obj} ({kind}) — ожидалось «{expected}», получено «{value ?? "нет объекта"}»");
        }

        foreach (var column in table.Columns)
        {
            var generated = column.ComputedColumnSql != null ? " GENERATED"
                : column.DefaultValueSql is { } sql ? $" DEFAULT {sql}"
                : column.PropertyMappings.Any(m => m.Property.ValueGenerated != ValueGenerated.Never) ? " IDENTITY" : "";
            Check("column", column.Name, column.StoreType + (column.IsNullable ? " NULL" : " NOT NULL") + generated);
        }
        foreach (var key in table.UniqueConstraints)
        {
            var kind = key == table.PrimaryKey ? "PRIMARY KEY" : "UNIQUE";
            Check("key", key.Name, $"{kind} ({Columns(key.Columns)})");
        }
        foreach (var key in table.ForeignKeyConstraints)
        {
            var target = key.PrincipalTable;
            var delete = key.OnDeleteAction.ToString() switch
            {
                "NoAction" => "",
                "SetNull" => " ON DELETE SET NULL",
                "SetDefault" => " ON DELETE SET DEFAULT",
                var action => $" ON DELETE {action.ToUpperInvariant()}"
            };
            Check("key", key.Name, $"FOREIGN KEY ({Columns(key.Columns)}) REFERENCES " +
                $"{target.Schema}.{target.Name}({Columns(key.PrincipalColumns)}){delete}");
        }
        foreach (var index in table.Indexes)
        {
            var order = index.IsDescending;
            var columns = index.Columns.Select((c, i) =>
                c.Name + (order != null && (order.Count == 0 || order[i]) ? " DESC" : ""));
            Check("index", index.Name, (index.IsUnique ? "UNIQUE " : "") + string.Join(", ", columns)
                + (index.Filter is null ? "" : $" WHERE {index.Filter}"));
        }
        if (name == "comments.comments")
        {
            Assert.DoesNotContain(actual, entry => entry.Key.Kind == "index" && entry.Value == "post_id, parent_id");
            Assert.Contains(table.Indexes, i => i.Name == "ix_comments_post_parent_created");
            Assert.Contains(table.Indexes, i => i.Name == "ix_comments_post_created");
        }
    }

    private static string Columns(IEnumerable<IColumn> columns) => string.Join(", ", columns.Select(c => c.Name));
}
