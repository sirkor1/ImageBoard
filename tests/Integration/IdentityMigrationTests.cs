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
        foreach (var schema in new[] { "public", "reading_history", "comments", "voting" })
            Assert.Equal(1L, await ScalarAsync<long>(connection,
                $"SELECT count(*) FROM {schema}.goose_db_version WHERE version_id = 20261228033700 AND is_applied"));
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
        Assert.True(await ScalarAsync<bool>(connection, "SELECT to_regclass('users.ignored_tags') IS NOT NULL"));
        Assert.True(await ScalarAsync<bool>(connection, "SELECT to_regclass('posts.ix_posts_fresh') IS NOT NULL"));
        Assert.Equal(1L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM public.goose_db_version WHERE version_id = 20261226191300 AND is_applied"));
        Assert.Equal(1L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM comments.goose_db_version WHERE version_id = 20261226191300 AND is_applied"));
        Assert.Equal(1L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM comments.goose_db_version WHERE version_id = 20261227164519 AND is_applied"));
        Assert.Equal(1L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM voting.goose_db_version WHERE version_id = 20261227174822 AND is_applied"));
        Assert.Equal(1L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM moderation.goose_db_version WHERE version_id = 20261227201200 AND is_applied"));
        Assert.Equal(1L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM moderation.goose_db_version WHERE version_id = 20261227204900 AND is_applied"));
        Assert.True(await ScalarAsync<bool>(connection,
            "SELECT to_regclass('posts.ix_posts_author') IS NOT NULL AND to_regclass('posts.ix_posts_personal') IS NULL"));
        Assert.True(await ScalarAsync<bool>(connection, "SELECT to_regclass('posts.ix_posts_community') IS NOT NULL"));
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
        Assert.Contains("identity.goose_db_version (SQLSTATE P0001)", output);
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
        Assert.DoesNotContain("fk_cross_owner", output);
        Assert.Contains("posts → identity", output);
    }

    [Fact]
    public async Task CommunitiesPhasePreservesExistingAccountsAndRejectsReferencesFromPosts()
    {
        await using var connection = await OpenAsync();
        await ExecuteAsync(connection, PriorIdentity);
        foreach (var phase in new[] { "bootstrap", "identity", "users", "communities", "posts", "comments", "voting", "moderation", "reading_history" })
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
        Assert.DoesNotContain("fk_cross_community", output);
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
    public async Task DecisionUpgradePreservesPendingReportsAndAllowsANewOneAfterClosing()
    {
        await using var connection = await OpenAsync();
        var (code, log) = await GooseTestDatabase.RunAsync(ConnectionString, phase: "bootstrap");
        Assert.True(code == 0, log);
        var previous = Directory.CreateTempSubdirectory("imageboard-moderation-");
        try
        {
            var path = Path.Combine("src", "Modules", "Moderation", "Persistence", "Migrations");
            const string initial = "20261227201200_create_reports.sql";
            Directory.CreateDirectory(Path.Combine(previous.FullName, path));
            File.Copy(Path.Combine(GooseTestDatabase.FindRepositoryRoot(), path, initial), Path.Combine(previous.FullName, path, initial));
            var (exitCode, output) = await GooseTestDatabase.RunAsync(ConnectionString, phase: "moderation", sqlRoot: previous.FullName);
            Assert.True(exitCode == 0, output);
        }
        finally
        {
            previous.Delete(recursive: true);
        }

        await ExecuteAsync(connection, """
            INSERT INTO moderation.reports
            SELECT gen_random_uuid(), gen_random_uuid(), 'post', target, target, 'spam', 'pending', now()
            FROM (SELECT gen_random_uuid() target) t;
            """);
        var id = await ScalarAsync<Guid>(connection, "SELECT id FROM moderation.reports");
        await GooseTestDatabase.MigrateAsync(ConnectionString);
        Assert.Equal(id, await ScalarAsync<Guid>(connection, "SELECT id FROM moderation.reports WHERE status = 'pending'"));
        await ExecuteAsync(connection, """
            INSERT INTO moderation.decisions (report_id, moderator_id, action, decided_at)
            SELECT id, gen_random_uuid(), 'dismiss', now() FROM moderation.reports;
            UPDATE moderation.reports SET status = 'closed';
            INSERT INTO moderation.reports
            SELECT gen_random_uuid(), reporter_id, target_type, target_id, post_id, 'other', 'pending', now() FROM moderation.reports;
            """);
        Assert.Equal(2L, await ScalarAsync<long>(connection, "SELECT count(*) FROM moderation.reports"));
        Assert.Equal(id, await ScalarAsync<Guid>(connection, "SELECT report_id FROM moderation.decisions"));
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
        Assert.Equal(0L, await ScalarAsync<long>(connection, "SELECT count(*) FROM posts.post_tags"));
        await ExecuteAsync(connection, """
            INSERT INTO posts.posts VALUES (gen_random_uuid(), gen_random_uuid(), NULL, 'Личный', now(), false);
            """);
        Assert.Equal(1L, await ScalarAsync<long>(connection, "SELECT count(*) FROM posts.posts WHERE community_id IS NULL"));
        Assert.Equal(2L, await ScalarAsync<long>(connection,
            "SELECT count(*) FROM posts.posts WHERE pg_visible_in_snapshot(created_xid, pg_current_snapshot())"));
    }

    private async Task MigrateLegacyCommentsAsync(bool includeParentIndex)
    {
        var (code, log) = await GooseTestDatabase.RunAsync(ConnectionString, phase: "bootstrap");
        Assert.True(code == 0, log);
        var previous = Directory.CreateTempSubdirectory("imageboard-comments-");
        try
        {
            var path = Path.Combine("src", "Modules", "Comments", "Persistence", "Migrations");
            var files = new List<string> { "20261226191300_create_comments.sql" };
            if (includeParentIndex)
            {
                files.Add("20261227154910_index_parent_replies.sql");
            }
            Directory.CreateDirectory(Path.Combine(previous.FullName, path));
            foreach (var file in files)
            {
                File.Copy(Path.Combine(GooseTestDatabase.FindRepositoryRoot(), path, file),
                    Path.Combine(previous.FullName, path, file));
            }
            var (exit, output) = await GooseTestDatabase.RunAsync(ConnectionString, phase: "comments", sqlRoot: previous.FullName);
            Assert.True(exit == 0, output);
        }
        finally
        {
            previous.Delete(recursive: true);
        }
    }

    [Fact]
    public async Task ParentIndexUpgradePreservesReplies()
    {
        await MigrateLegacyCommentsAsync(includeParentIndex: false);
        await using var connection = await OpenAsync();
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
    public async Task CommentUpgradePreservesIdsAndBackfillsEachLevelBeyondTheReplyLimit()
    {
        await MigrateLegacyCommentsAsync(includeParentIndex: true);
        await using var connection = await OpenAsync();
        await ExecuteAsync(connection, """
            CREATE TEMP TABLE original AS
            WITH nodes AS (
                SELECT gen_random_uuid() AS id, post_id, n
                FROM (VALUES (gen_random_uuid()), (gen_random_uuid())) posts(post_id)
                CROSS JOIN generate_series(0, 120) n
            )
            SELECT id, post_id, lag(id) OVER (PARTITION BY post_id ORDER BY n) AS parent_id,
                   gen_random_uuid() AS author_id, 'Реплика ' || n AS text, now() AS created_at, n AS expected_depth
            FROM nodes;
            INSERT INTO comments.comments (id, post_id, parent_id, author_id, text, created_at)
            SELECT id, post_id, parent_id, author_id, text, created_at FROM original;
            """);

        await GooseTestDatabase.MigrateAsync(ConnectionString);

        Assert.Equal(2L, await ScalarAsync<long>(connection, """
            SELECT count(*) FROM information_schema.columns
            WHERE table_schema = 'comments' AND table_name = 'comments' AND column_name IN ('depth', 'status')
              AND data_type = 'smallint' AND is_nullable = 'NO' AND column_default IS NULL
            """));
        Assert.Equal(242L, await ScalarAsync<long>(connection, "SELECT count(*) FROM comments.comments"));
        Assert.Equal(242L, await ScalarAsync<long>(connection, """
            SELECT count(*) FROM comments.comments c JOIN original o USING (id, post_id, author_id, text, created_at)
            WHERE c.parent_id IS NOT DISTINCT FROM o.parent_id AND c.depth = o.expected_depth
              AND c.legacy_depth IS NULL AND c.status = 0
            """));
    }

    [Fact]
    public async Task CommentUpgradePreservesDepthBeyondSmallintForExistingChains()
    {
        await MigrateLegacyCommentsAsync(includeParentIndex: true);
        await using var connection = await OpenAsync();
        await ExecuteAsync(connection, """
            WITH nodes AS (SELECT gen_random_uuid() AS id, n FROM generate_series(0, 32768) n)
            INSERT INTO comments.comments (id, post_id, parent_id, author_id, text, created_at)
            SELECT id, '2b717705-8fab-4a1f-a99d-46e58926686e', lag(id) OVER (ORDER BY n),
                   gen_random_uuid(), n::text, now()
            FROM nodes;
            ANALYZE comments.comments;
            """);

        await GooseTestDatabase.MigrateAsync(ConnectionString);

        Assert.Equal(1L, await ScalarAsync<long>(connection, """
            SELECT count(*) FROM information_schema.columns
            WHERE table_schema = 'comments' AND table_name = 'comments' AND column_name = 'legacy_depth'
              AND data_type = 'integer' AND is_nullable = 'YES' AND column_default IS NULL
            """));
        Assert.Equal(32768L, await ScalarAsync<long>(connection, """
            SELECT count(*) FROM comments.comments WHERE depth = text::integer AND legacy_depth IS NULL
            """));
        Assert.Equal(1L, await ScalarAsync<long>(connection, """
            SELECT count(*) FROM comments.comments
            WHERE text = '32768' AND depth = 32767 AND legacy_depth = 32768 AND status = 0
            """));
    }

    [Fact]
    public async Task CommentUpgradeRollsBackOnCycleAndSucceedsAfterRepair()
    {
        await MigrateLegacyCommentsAsync(includeParentIndex: true);
        await using var connection = await OpenAsync();
        await ExecuteAsync(connection, """
            INSERT INTO comments.comments (id, post_id, author_id, text, created_at)
            VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), 'Корень', now());
            INSERT INTO comments.comments (id, post_id, parent_id, author_id, text, created_at)
            SELECT gen_random_uuid(), post_id, id, gen_random_uuid(), 'Ответ', now() FROM comments.comments;
            UPDATE comments.comments SET parent_id = (SELECT id FROM comments.comments WHERE text = 'Ответ')
            WHERE text = 'Корень';
            """);

        var (exitCode, output) = await GooseTestDatabase.RunAsync(ConnectionString, phase: "comments");

        Assert.NotEqual(0, exitCode);
        Assert.Contains("comments.goose_db_version (SQLSTATE 23502)", output);
        Assert.Equal(0L, await ScalarAsync<long>(connection, """
            SELECT count(*) FROM information_schema.columns
            WHERE table_schema = 'comments' AND table_name = 'comments' AND column_name IN ('depth', 'status', 'legacy_depth')
            """));
        await ExecuteAsync(connection, "UPDATE comments.comments SET parent_id = NULL WHERE text = 'Корень'");
        await GooseTestDatabase.MigrateAsync(ConnectionString);
        Assert.Equal((short)1, await ScalarAsync<short>(connection, "SELECT depth FROM comments.comments WHERE text = 'Ответ'"));
    }

    [Fact]
    public async Task CommentChecksRejectInvalidDepthStatusAndDeletedText()
    {
        await GooseTestDatabase.MigrateAsync(ConnectionString);
        await using var connection = await OpenAsync();
        await ExecuteAsync(connection, """
            INSERT INTO comments.comments (id, post_id, author_id, text, created_at, depth, status)
            VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), 'Корень', now(), 0, 0);
            INSERT INTO comments.comments (id, post_id, parent_id, author_id, text, created_at, depth, status)
            SELECT gen_random_uuid(), post_id, id, gen_random_uuid(), 'Ответ', now(), 1, 0 FROM comments.comments;
            """);

        foreach (var (assignment, constraint) in new[]
        {
            ("depth = 1 WHERE parent_id IS NULL", "ck_comments_depth"),
            ("depth = 0 WHERE parent_id IS NOT NULL", "ck_comments_depth"),
            ("depth = -1 WHERE parent_id IS NOT NULL", "ck_comments_depth"),
            ("legacy_depth = 32768 WHERE parent_id IS NOT NULL", "ck_comments_legacy_depth"),
            ("depth = 32767, legacy_depth = 32767 WHERE parent_id IS NOT NULL", "ck_comments_legacy_depth"),
            ("status = -1", "ck_comments_status"),
            ("status = 3", "ck_comments_status"),
            ("status = 1", "ck_comments_deleted_text"),
            ("status = 2", "ck_comments_deleted_text"),
            ("status = 1, text = 'Комментарий удалён модератором'", "ck_comments_deleted_text"),
            ("status = 2, text = 'Комментарий удалён пользователем'", "ck_comments_deleted_text"),
            ("status = 1, text = 'Комментарий удалён пользователем '", "ck_comments_deleted_text"),
            ("status = 2, text = 'Комментарий удалён модератором '", "ck_comments_deleted_text")
        })
        {
            var denied = await Assert.ThrowsAsync<PostgresException>(() =>
                ExecuteAsync(connection, $"UPDATE comments.comments SET {assignment}"));
            Assert.Equal(PostgresErrorCodes.CheckViolation, denied.SqlState);
            Assert.Equal(constraint, denied.ConstraintName);
        }

        await ExecuteAsync(connection, """
            UPDATE comments.comments SET status = 1, text = 'Комментарий удалён пользователем' WHERE parent_id IS NULL;
            UPDATE comments.comments SET status = 2, text = 'Комментарий удалён модератором' WHERE parent_id IS NOT NULL;
            """);
        Assert.Equal(2L, await ScalarAsync<long>(connection, "SELECT count(*) FROM comments.comments WHERE status <> 0"));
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
            INSERT INTO comments.comments (id, post_id, author_id, text, created_at, depth, status)
            SELECT gen_random_uuid(), id, gen_random_uuid(), 'Родитель', now(), 0, 0 FROM posts.posts;
            """);
        var invalid = await Assert.ThrowsAsync<PostgresException>(() => ExecuteAsync(connection, """
            INSERT INTO comments.comments (id, post_id, parent_id, author_id, text, created_at, depth, status)
            SELECT gen_random_uuid(), gen_random_uuid(), id, gen_random_uuid(), 'Ответ', now(), 1, 0 FROM comments.comments;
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
        Assert.Equal("status,text", await ScalarAsync<string>(connection, """
            SELECT string_agg(column_name, ',' ORDER BY column_name) FROM information_schema.columns
            WHERE table_schema = 'comments' AND table_name = 'comments'
              AND has_column_privilege('comments.comments', column_name, 'UPDATE')
            """));
        await ExecuteAsync(connection, """
            INSERT INTO comments.comments (id, post_id, author_id, text, created_at, depth, status)
            VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), 'Реплика', now(), 0, 0);
            UPDATE comments.comments SET status = 1, text = 'Комментарий удалён пользователем';
            """);
        Assert.Equal("Комментарий удалён пользователем", await ScalarAsync<string>(connection,
            "SELECT text FROM comments.comments WHERE status = 1"));
        await ExecuteAsync(connection, "UPDATE posts.posts SET is_hidden = true; UPDATE moderation.reports SET status = 'closed'");
        foreach (var statement in new[] { "DELETE FROM posts.posts", "UPDATE posts.posts SET text = 'Чужой'",
                     "DELETE FROM posts.goose_db_version", "DELETE FROM comments.comments",
                     "UPDATE comments.comments SET author_id = gen_random_uuid()",
                     "UPDATE comments.comments SET depth = 0", "DELETE FROM comments.goose_db_version",
                     "UPDATE voting.votes SET user_id = gen_random_uuid()", "DELETE FROM voting.scores",
                     "DELETE FROM voting.goose_db_version", "DELETE FROM moderation.goose_db_version",
                     "UPDATE moderation.reports SET reason = 'other'", "DELETE FROM moderation.reports",
                     "UPDATE moderation.decisions SET action = 'hide'", "DELETE FROM moderation.decisions" })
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
            Assert.DoesNotContain("CREATE TABLE", output);
            Assert.Contains("identity.goose_db_version", output);
            Assert.Contains("SQLSTATE 42501", output);
            Assert.Contains("version=20261225190000", output);
            Assert.True(await ScalarAsync<bool>(connection,
                "SELECT to_regclass('identity.uncommitted') IS NULL AND to_regclass('posts.forbidden') IS NULL"));
            Assert.Equal(0L, await AppliedVersionCountAsync(connection, "identity.goose_db_version"));
            await File.WriteAllTextAsync(Path.Combine(migrations.FullName, "20261225190000_foreign_ddl.sql"), """
                -- +goose Up
                SELECT 'PrivateMarker'::integer;
                """);
            var (invalidCode, invalidOutput) = await GooseTestDatabase.RunAsync(settings.ConnectionString,
                phase: "identity", sqlRoot: tempRoot.FullName);
            Assert.NotEqual(0, invalidCode);
            Assert.DoesNotContain("PrivateMarker", invalidOutput);
            Assert.Contains("SQLSTATE 22P02", invalidOutput);
            Assert.Contains("version=20261225190000", invalidOutput);
            Assert.Contains("position=8", invalidOutput);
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
