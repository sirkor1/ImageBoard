using Npgsql;
using Testcontainers.PostgreSql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Trait("Category", "Docker")]
public sealed class IdentityMigrationTests : IAsyncLifetime
{
    private const long InitialVersion = 20261225190000;
    private const string ApiPassword = "Test database API password";
    private const string PriorIdentity = """
        CREATE SCHEMA identity;
        CREATE TABLE identity."__EFMigrationsHistory" (
            "MigrationId" varchar(150) PRIMARY KEY,
            "ProductVersion" varchar(32) NOT NULL);
        INSERT INTO identity."__EFMigrationsHistory" VALUES ('20261225183631_InitialIdentity', '10.0.16');
        CREATE TABLE identity.accounts (
            id uuid NOT NULL, username varchar(32) NOT NULL,
            normalized_username varchar(32) COLLATE "C" NOT NULL, password_hash text NOT NULL,
            CONSTRAINT pk_accounts PRIMARY KEY (id));
        CREATE UNIQUE INDEX ux_accounts_normalized_username ON identity.accounts (normalized_username);
        INSERT INTO identity.accounts VALUES ('2b717705-8fab-4a1f-a99d-46e58926686e', 'Reader', 'READER', 'old_hash');
        """;

    private readonly PostgreSqlContainer postgres = new PostgreSqlBuilder("postgres:18").WithDatabase("imageboard").Build();
    private string ConnectionString => postgres.GetConnectionString();

    public async Task InitializeAsync()
    {
        using var timeout = new CancellationTokenSource(TimeSpan.FromMinutes(2));
        await postgres.StartAsync(timeout.Token);
    }

    public async Task DisposeAsync() => await postgres.DisposeAsync();

    [Fact]
    public async Task ConcurrentAndRepeatedRunsApplyEachVersionOnlyOnce()
    {
        var first = GooseTestDatabase.MigrateAsync(ConnectionString);
        var second = GooseTestDatabase.MigrateAsync(ConnectionString);
        await Task.WhenAll(first, second);
        await GooseTestDatabase.MigrateAsync(ConnectionString);

        await using var connection = await OpenAsync();
        Assert.Equal(1L, await AppliedVersionCountAsync(connection, "public.goose_db_version"));
        Assert.Equal(1L, await AppliedVersionCountAsync(connection, "identity.goose_db_version"));
        Assert.Equal(1L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM users.goose_db_version WHERE version_id = 20261225210000 AND is_applied"));
        Assert.Equal(1L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM public.goose_db_version WHERE version_id = 20261225214700 AND is_applied"));
        Assert.Equal(1L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM communities.goose_db_version WHERE version_id = 20261225214700 AND is_applied"));
        Assert.Equal(1L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM communities.goose_db_version WHERE version_id = 20261226001400 AND is_applied"));
        Assert.Equal(1L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM public.goose_db_version WHERE version_id = 20261226073500 AND is_applied"));
        Assert.Equal(1L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM posts.goose_db_version WHERE version_id = 20261226073500 AND is_applied"));
        Assert.Equal(1L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM posts.goose_db_version WHERE version_id = 20261226075400 AND is_applied"));
        Assert.Equal(1L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM posts.goose_db_version WHERE version_id = 20261226081500 AND is_applied"));
        Assert.Equal(1L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM posts.goose_db_version WHERE version_id = 20261226085000 AND is_applied"));
        Assert.True(await ScalarAsync<bool>(connection, "SELECT to_regclass('posts.ix_posts_fresh') IS NOT NULL"));
        Assert.Equal(1L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM public.goose_db_version WHERE version_id = 20261226191300 AND is_applied"));
        Assert.Equal(1L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM comments.goose_db_version WHERE version_id = 20261226191300 AND is_applied"));
        Assert.True(await ScalarAsync<bool>(connection,
            "SELECT to_regclass('posts.ix_posts_author') IS NOT NULL AND to_regclass('posts.ix_posts_personal') IS NULL"));
        Assert.Equal(0L, await ScalarAsync<long>(connection, "SELECT count(*) FROM identity.accounts"));
        Assert.Equal(0L, await ScalarAsync<long>(connection, "SELECT count(*) FROM identity.sessions"));
    }

    [Fact]
    public async Task AdoptsLegacyIdentityAndPreservesAccountAndUniqueness()
    {
        await using var connection = await OpenAsync();
        await ExecuteAsync(connection, PriorIdentity);

        await GooseTestDatabase.MigrateAsync(ConnectionString);

        Assert.Equal(1L, await AppliedVersionCountAsync(connection, "identity.goose_db_version"));
        Assert.Equal("2b717705-8fab-4a1f-a99d-46e58926686e|Reader|READER|old_hash",
            await ScalarAsync<string>(connection, "SELECT id || '|' || username || '|' || normalized_username || '|' || password_hash FROM identity.accounts"));
        var duplicate = await Assert.ThrowsAsync<PostgresException>(() => ExecuteAsync(connection, """
            INSERT INTO identity.accounts VALUES ('94963573-393f-46a1-bfd2-236bb6c3e9a1', 'READER', 'READER', 'test_hash')
            """));
        Assert.Equal(PostgresErrorCodes.UniqueViolation, duplicate.SqlState);
    }

    [Fact]
    public async Task RejectsMismatchedLegacyIndexAndRetriesAfterRepair()
    {
        await using var connection = await OpenAsync();
        await ExecuteAsync(connection, PriorIdentity + """

            DROP INDEX identity.ux_accounts_normalized_username;
            CREATE UNIQUE INDEX ux_accounts_normalized_username ON identity.accounts (normalized_username)
                WHERE normalized_username <> 'READER';
            """);

        var (exitCode, output) = await GooseTestDatabase.RunAsync(ConnectionString);

        Assert.NotEqual(0, exitCode);
        Assert.Contains("ux_accounts_normalized_username", output);
        Assert.Equal(1L, await AppliedVersionCountAsync(connection, "public.goose_db_version"));
        Assert.Equal(0L, await AppliedVersionCountAsync(connection, "identity.goose_db_version"));
        Assert.Equal(1L, await ScalarAsync<long>(connection, "SELECT count(*) FROM identity.accounts"));

        await ExecuteAsync(connection, """
            DROP INDEX identity.ux_accounts_normalized_username;
            CREATE UNIQUE INDEX ux_accounts_normalized_username ON identity.accounts (normalized_username);
            """);
        await GooseTestDatabase.MigrateAsync(ConnectionString);
        Assert.Equal(1L, await AppliedVersionCountAsync(connection, "identity.goose_db_version"));
        Assert.Equal(1L, await ScalarAsync<long>(connection, "SELECT count(*) FROM identity.accounts"));
    }

    [Fact]
    public async Task AcceptsInternalForeignKeyAndRejectsCrossModuleForeignKey()
    {
        await GooseTestDatabase.MigrateAsync(ConnectionString);
        await using var connection = await OpenAsync();
        await ExecuteAsync(connection, """
            CREATE TABLE posts.replies (post_id uuid REFERENCES posts.posts (id));
            """);
        await GooseTestDatabase.MigrateAsync(ConnectionString);

        await ExecuteAsync(connection, """
            ALTER TABLE posts.posts ADD CONSTRAINT fk_cross_owner FOREIGN KEY (author_id) REFERENCES identity.accounts (id);
            """);
        var (exitCode, output) = await GooseTestDatabase.RunAsync(ConnectionString);

        Assert.NotEqual(0, exitCode);
        Assert.Contains("fk_cross_owner", output);
        Assert.Contains("posts → identity", output);
    }

    [Fact]
    public async Task CommunitiesPhasePreservesExistingAccountsAndRejectsReferencesFromPosts()
    {
        await using var connection = await OpenAsync();
        await ExecuteAsync(connection, PriorIdentity);
        foreach (var phase in new[] { "bootstrap", "identity", "users", "communities", "posts", "comments" })
        {
            var (code, log) = await GooseTestDatabase.RunAsync(ConnectionString, phase: phase);
            Assert.True(code == 0, log);
        }

        Assert.Equal("Reader", await ScalarAsync<string>(connection,
            "SELECT username FROM identity.accounts WHERE id = '2b717705-8fab-4a1f-a99d-46e58926686e'"));
        Assert.Equal(0L, await ScalarAsync<long>(connection, "SELECT count(*) FROM communities.memberships"));
        await ExecuteAsync(connection, """
            ALTER TABLE posts.posts ADD CONSTRAINT fk_cross_community
                FOREIGN KEY (community_id) REFERENCES communities.communities (id);
            """);
        var (exitCode, output) = await GooseTestDatabase.RunAsync(ConnectionString, phase: "communities");
        Assert.NotEqual(0, exitCode);
        Assert.Contains("fk_cross_community", output);
        Assert.Contains("posts → communities", output);
    }

    [Fact]
    public async Task MembershipUpgradePreservesExistingOwnerAndAllowsNewMember()
    {
        var (code, log) = await GooseTestDatabase.RunAsync(ConnectionString, phase: "bootstrap");
        Assert.True(code == 0, log);
        var previous = Directory.CreateTempSubdirectory("imageboard-communities-");
        try
        {
            var path = Path.Combine("src", "Modules", "Communities", "Persistence", "Migrations");
            const string initial = "20261225214700_create_communities.sql";
            Directory.CreateDirectory(Path.Combine(previous.FullName, path));
            File.Copy(Path.Combine(GooseTestDatabase.FindRepositoryRoot(), path, initial),
                Path.Combine(previous.FullName, path, initial));
            var (initialCode, output) = await GooseTestDatabase.RunAsync(ConnectionString,
                phase: "communities", sqlRoot: previous.FullName);
            Assert.True(initialCode == 0, output);
        }
        finally
        {
            previous.Delete(recursive: true);
        }

        await using var connection = await OpenAsync();
        await ExecuteAsync(connection, """
            INSERT INTO communities.communities VALUES (gen_random_uuid(), 'Клуб', 'КЛУБ', 'Правила');
            INSERT INTO communities.memberships SELECT id, gen_random_uuid(), 'owner' FROM communities.communities;
            """);
        const string query = "SELECT community_id || ':' || user_id FROM communities.memberships WHERE role = 'owner'";
        var original = await ScalarAsync<string>(connection, query);
        await GooseTestDatabase.MigrateAsync(ConnectionString);
        await ExecuteAsync(connection, """
            INSERT INTO communities.memberships SELECT id, gen_random_uuid(), 'member' FROM communities.communities;
            """);
        await GooseTestDatabase.MigrateAsync(ConnectionString);
        Assert.Equal(original, await ScalarAsync<string>(connection, query));
        Assert.Equal(1L, await ScalarAsync<long>(connection, "SELECT count(*) FROM communities.removable_memberships"));
    }

    [Fact]
    public async Task PersonalPostsUpgradePreservesCommunityLinkAndAllowsNull()
    {
        await using var connection = await OpenAsync();
        var (code, log) = await GooseTestDatabase.RunAsync(ConnectionString, phase: "bootstrap");
        Assert.True(code == 0, log);
        var previous = Directory.CreateTempSubdirectory("imageboard-posts-");
        try
        {
            var path = Path.Combine("src", "Modules", "Posts", "Persistence", "Migrations");
            const string initial = "20261226073500_create_posts.sql";
            Directory.CreateDirectory(Path.Combine(previous.FullName, path));
            File.Copy(Path.Combine(GooseTestDatabase.FindRepositoryRoot(), path, initial),
                Path.Combine(previous.FullName, path, initial));
            var (exitCode, output) = await GooseTestDatabase.RunAsync(ConnectionString, phase: "posts", sqlRoot: previous.FullName);
            Assert.True(exitCode == 0, output);
        }
        finally
        {
            previous.Delete(recursive: true);
        }

        await ExecuteAsync(connection, """
            INSERT INTO posts.posts VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), 'Старый', now(), false);
            """);
        const string query = "SELECT community_id FROM posts.posts WHERE text = 'Старый'";
        var original = await ScalarAsync<Guid>(connection, query);
        await GooseTestDatabase.MigrateAsync(ConnectionString);
        Assert.Equal(original, await ScalarAsync<Guid>(connection, query));
        await ExecuteAsync(connection, """
            INSERT INTO posts.posts VALUES (gen_random_uuid(), gen_random_uuid(), NULL, 'Личный', now(), false);
            """);
        Assert.Equal(1L, await ScalarAsync<long>(connection, "SELECT count(*) FROM posts.posts WHERE community_id IS NULL"));
        Assert.Equal(2L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM posts.posts WHERE pg_visible_in_snapshot(created_xid, pg_current_snapshot())"));
    }

    [Fact]
    public async Task ParentIndexUpgradePreservesReplies()
    {
        await using var connection = await OpenAsync();
        var (code, log) = await GooseTestDatabase.RunAsync(ConnectionString, phase: "bootstrap");
        Assert.True(code == 0, log);
        var previous = Directory.CreateTempSubdirectory("imageboard-comments-");
        try
        {
            var path = Path.Combine("src", "Modules", "Comments", "Persistence", "Migrations");
            const string initial = "20261226191300_create_comments.sql";
            Directory.CreateDirectory(Path.Combine(previous.FullName, path));
            File.Copy(Path.Combine(GooseTestDatabase.FindRepositoryRoot(), path, initial),
                Path.Combine(previous.FullName, path, initial));
            var (exit, output) = await GooseTestDatabase.RunAsync(ConnectionString, phase: "comments", sqlRoot: previous.FullName);
            Assert.True(exit == 0, output);
        }
        finally
        {
            previous.Delete(recursive: true);
        }

        await ExecuteAsync(connection, """
            INSERT INTO comments.comments (id, post_id, author_id, text, created_at)
            VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), 'Корень', now());
            INSERT INTO comments.comments (id, post_id, parent_id, author_id, text, created_at)
            SELECT gen_random_uuid(), post_id, id, gen_random_uuid(), 'Ответ', now() FROM comments.comments;
            """);
        await GooseTestDatabase.MigrateAsync(ConnectionString);
        Assert.True(await ScalarAsync<bool>(connection,
            "SELECT to_regclass('comments.ix_comments_post_parent_created') IS NOT NULL"));
        Assert.Equal("Ответ", await ScalarAsync<string>(connection, """
            SELECT c.text FROM comments.comments p JOIN comments.comments c
              ON c.post_id = p.post_id AND c.parent_id = p.id WHERE p.text = 'Корень'
            """));
    }

    [Fact]
    public async Task CommentsMigrationPreservesPostsAndRejectsCrossPostForeignKeys()
    {
        await using var connection = await OpenAsync();
        foreach (var phase in new[] { "bootstrap", "posts" })
        {
            var (code, log) = await GooseTestDatabase.RunAsync(ConnectionString, phase: phase);
            Assert.True(code == 0, log);
        }
        await ExecuteAsync(connection, """
            INSERT INTO posts.posts (id, author_id, text, published_at, is_hidden)
            VALUES (gen_random_uuid(), gen_random_uuid(), 'Существующий пост', now(), false);
            """);

        await GooseTestDatabase.MigrateAsync(ConnectionString);
        Assert.Equal("Существующий пост", await ScalarAsync<string>(connection, "SELECT text FROM posts.posts"));
        await ExecuteAsync(connection, """
            INSERT INTO comments.comments (id, post_id, author_id, text, created_at)
            SELECT gen_random_uuid(), id, gen_random_uuid(), 'Родитель', now() FROM posts.posts;
            """);
        var invalid = await Assert.ThrowsAsync<PostgresException>(() => ExecuteAsync(connection, """
            INSERT INTO comments.comments (id, post_id, parent_id, author_id, text, created_at)
            SELECT gen_random_uuid(), gen_random_uuid(), id, gen_random_uuid(), 'Ответ', now() FROM comments.comments;
            """));
        Assert.Equal(PostgresErrorCodes.ForeignKeyViolation, invalid.SqlState);
        Assert.Equal("fk_comments_parent", invalid.ConstraintName);
        await GooseTestDatabase.MigrateAsync(ConnectionString);
        Assert.Equal("Родитель", await ScalarAsync<string>(connection, "SELECT text FROM comments.comments"));
    }

    [Fact]
    public async Task LocalApiRoleCanRegisterWithoutSchemaOrMigrationHistoryWriteAccess()
    {
        var (exitCode, output) = await GooseTestDatabase.RunAsync(ConnectionString, ApiPassword);
        Assert.True(exitCode == 0, output);

        var settings = new NpgsqlConnectionStringBuilder(ConnectionString)
        {
            Username = "imageboard_api",
            Password = ApiPassword
        };
        await using var connection = new NpgsqlConnection(settings.ConnectionString);
        await connection.OpenAsync();
        await ExecuteAsync(connection, """
            INSERT INTO identity.accounts VALUES ('d06910f7-6306-4f4e-b9a2-7f9b887b3fa5', 'reader', 'READER', 'test_hash');
            INSERT INTO identity.sessions VALUES ('1d2f9841-1959-4431-9942-1c2566926e91', 'd06910f7-6306-4f4e-b9a2-7f9b887b3fa5', now());
            """);
        Assert.Equal(1L, await ScalarAsync<long>(connection, "SELECT count(*) FROM identity.sessions"));
        await ExecuteAsync(connection, "DELETE FROM identity.sessions");
        Assert.Equal(0L, await ScalarAsync<long>(connection, "SELECT count(*) FROM identity.sessions"));
        var ddl = await Assert.ThrowsAsync<PostgresException>(() => ExecuteAsync(connection, "CREATE TABLE identity.unexpected (id int)"));
        Assert.Equal(PostgresErrorCodes.InsufficientPrivilege, ddl.SqlState);
        var history = await Assert.ThrowsAsync<PostgresException>(() => ExecuteAsync(connection, "DELETE FROM identity.goose_db_version"));
        Assert.Equal(PostgresErrorCodes.InsufficientPrivilege, history.SqlState);
        var profiles = await Assert.ThrowsAsync<PostgresException>(() => ExecuteAsync(connection, "DELETE FROM users.profiles"));
        Assert.Equal(PostgresErrorCodes.InsufficientPrivilege, profiles.SqlState);
        var usersHistory = await Assert.ThrowsAsync<PostgresException>(() => ExecuteAsync(connection, "DELETE FROM users.goose_db_version"));
        Assert.Equal(PostgresErrorCodes.InsufficientPrivilege, usersHistory.SqlState);
        var memberships = await Assert.ThrowsAsync<PostgresException>(() => ExecuteAsync(connection, "DELETE FROM communities.memberships"));
        Assert.Equal(PostgresErrorCodes.InsufficientPrivilege, memberships.SqlState);
        await ExecuteAsync(connection, """
            INSERT INTO communities.communities VALUES (gen_random_uuid(), 'Клуб', 'КЛУБ', 'Правила');
            INSERT INTO communities.memberships SELECT id, gen_random_uuid(), 'owner' FROM communities.communities;
            INSERT INTO communities.memberships SELECT id, gen_random_uuid(), 'member' FROM communities.communities;
            DELETE FROM communities.removable_memberships;
            """);
        Assert.Equal("owner", await ScalarAsync<string>(connection, "SELECT string_agg(role, ',') FROM communities.memberships"));
        var invalidRole = await Assert.ThrowsAsync<PostgresException>(() => ExecuteAsync(connection,
            "INSERT INTO communities.memberships SELECT id, gen_random_uuid(), 'admin' FROM communities.communities"));
        Assert.Equal(PostgresErrorCodes.CheckViolation, invalidRole.SqlState);
        var communitiesHistory = await Assert.ThrowsAsync<PostgresException>(() => ExecuteAsync(connection, "DELETE FROM communities.goose_db_version"));
        Assert.Equal(PostgresErrorCodes.InsufficientPrivilege, communitiesHistory.SqlState);
        foreach (var statement in new[] { "DELETE FROM posts.posts", "UPDATE posts.posts SET is_hidden = true",
                     "DELETE FROM posts.goose_db_version", "DELETE FROM comments.comments",
                     "UPDATE comments.comments SET text = 'Изменено'", "DELETE FROM comments.goose_db_version" })
        {
            var denied = await Assert.ThrowsAsync<PostgresException>(() => ExecuteAsync(connection, statement));
            Assert.Equal(PostgresErrorCodes.InsufficientPrivilege, denied.SqlState);
        }
    }

    [Fact]
    public async Task ModuleRoleRejectsForeignDdlAndRollsBackFailedMigration()
    {
        var (bootstrapCode, bootstrapOutput) = await GooseTestDatabase.RunAsync(ConnectionString, phase: "bootstrap");
        Assert.True(bootstrapCode == 0, bootstrapOutput);
        await using var connection = await OpenAsync();
        await ExecuteAsync(connection, """
            CREATE ROLE test_identity_migrator LOGIN PASSWORD 'Temp role for migration tests';
            GRANT USAGE, CREATE ON SCHEMA identity TO test_identity_migrator;
            """);
        var settings = new NpgsqlConnectionStringBuilder(ConnectionString)
        {
            Username = "test_identity_migrator",
            Password = "Temp role for migration tests"
        };
        var tempRoot = Directory.CreateTempSubdirectory("imageboard-migration-test-");
        try
        {
            var migrations = Directory.CreateDirectory(Path.Combine(tempRoot.FullName,
                "src", "Modules", "Identity", "Persistence", "Migrations"));
            await File.WriteAllTextAsync(Path.Combine(migrations.FullName, "20261225190000_foreign_ddl.sql"), """
                -- +goose Up
                CREATE TABLE identity.uncommitted (id int);
                CREATE TABLE posts.forbidden (id int);
                """);
            var (badCode, output) = await GooseTestDatabase.RunAsync(settings.ConnectionString,
                phase: "identity", sqlRoot: tempRoot.FullName);

            Assert.NotEqual(0, badCode);
            Assert.Contains("permission denied for schema posts", output);
            Assert.True(await ScalarAsync<bool>(connection,
                "SELECT to_regclass('identity.uncommitted') IS NULL AND to_regclass('posts.forbidden') IS NULL"));
            Assert.Equal(0L, await AppliedVersionCountAsync(connection, "identity.goose_db_version"));
        }
        finally
        {
            tempRoot.Delete(recursive: true);
        }

        var (retryCode, retryOutput) = await GooseTestDatabase.RunAsync(settings.ConnectionString, phase: "identity");
        Assert.True(retryCode == 0, retryOutput);
        Assert.Equal(1L, await AppliedVersionCountAsync(connection, "identity.goose_db_version"));
    }

    private async Task<NpgsqlConnection> OpenAsync()
    {
        var connection = new NpgsqlConnection(ConnectionString);
        await connection.OpenAsync();
        return connection;
    }

    private static async Task<long> AppliedVersionCountAsync(NpgsqlConnection connection, string table) =>
        await ScalarAsync<long>(connection, $"SELECT count(*) FROM {table} WHERE version_id = {InitialVersion} AND is_applied");

    private static async Task<T> ScalarAsync<T>(NpgsqlConnection connection, string sql)
    {
        await using var command = new NpgsqlCommand(sql, connection);
        return Assert.IsType<T>(await command.ExecuteScalarAsync());
    }

    private static async Task ExecuteAsync(NpgsqlConnection connection, string sql)
    {
        await using var command = new NpgsqlCommand(sql, connection);
        await command.ExecuteNonQueryAsync();
    }
}
