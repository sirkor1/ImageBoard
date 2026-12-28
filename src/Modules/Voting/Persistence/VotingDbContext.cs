using ImageBoard.Modules.Voting.Domain;
using Microsoft.EntityFrameworkCore;
using Npgsql;

namespace ImageBoard.Modules.Voting.Persistence;

internal sealed class VotingDbContext(DbContextOptions<VotingDbContext> options) : DbContext(options)
{
    public DbSet<Vote> Votes => Set<Vote>();
    public DbSet<VoteScore> Scores => Set<VoteScore>();

    internal async Task<int> ApplyAsync(List<(VoteInput Vote, Guid PostId)> votes, DateTimeOffset now,
        CancellationToken cancellationToken)
    {
        var kinds = votes.Select(v => v.Vote.Kind).ToArray();
        var ids = votes.Select(v => v.Vote.Id).ToArray();
        var users = votes.Select(v => v.Vote.UserId).ToArray();
        var values = votes.Select(v => v.Vote.Value).ToArray();

        // Все реплики сначала захватывают цели в одном порядке. Иначе UPDATE и DELETE
        // разных пакетов могут ждать друг друга даже при упорядоченном INSERT.
        var acquire = new NpgsqlBatchCommand("""
            SELECT pg_advisory_xact_lock(lock_id)
            FROM (
                SELECT DISTINCT hashtextextended('voting:' || kind || ':' || target_id::text, 0) AS lock_id
                FROM unnest($1::text[], $2::uuid[]) AS i(kind, target_id)
                ORDER BY lock_id
            ) AS targets
            """);
        acquire.Parameters.Add(new NpgsqlParameter { Value = kinds });
        acquire.Parameters.Add(new NpgsqlParameter { Value = ids });

        // Отдельная команда в READ COMMITTED получает свежий снимок после ожидания.
        var apply = new NpgsqlBatchCommand("""
            WITH inputs AS (
                SELECT * FROM unnest($1::text[], $2::uuid[], $3::uuid[], $4::smallint[], $5::uuid[])
                    AS i(kind, target_id, user_id, value, post_id)
            ), chosen AS (
                INSERT INTO voting.votes AS v (kind, target_id, user_id, value)
                SELECT kind, target_id, user_id, value FROM inputs WHERE value <> 0 ORDER BY kind, target_id, user_id
                ON CONFLICT (kind, target_id, user_id) DO UPDATE SET value = EXCLUDED.value
                WHERE v.value <> EXCLUDED.value
                RETURNING kind, target_id, user_id, NEW.value - COALESCE(OLD.value, 0) AS delta
            ), cancelled AS (
                DELETE FROM voting.votes AS v USING inputs AS i
                WHERE i.value = 0 AND (v.kind, v.target_id, v.user_id) = (i.kind, i.target_id, i.user_id)
                RETURNING v.kind, v.target_id, v.user_id, -v.value AS delta
            ), changes AS (
                SELECT * FROM chosen UNION ALL SELECT * FROM cancelled
            ), pending AS (
                INSERT INTO voting.pending_views AS v (user_id, post_id, viewed_at)
                SELECT DISTINCT user_id, post_id, $6::timestamptz
                FROM changes JOIN inputs USING (kind, target_id, user_id)
                ORDER BY user_id, post_id
                ON CONFLICT (user_id, post_id) DO UPDATE SET viewed_at = greatest(v.viewed_at, EXCLUDED.viewed_at)
            ), totals AS (
                INSERT INTO voting.scores AS s (kind, target_id, score)
                SELECT kind, target_id, sum(delta) FROM changes
                GROUP BY kind, target_id ORDER BY kind, target_id
                ON CONFLICT (kind, target_id) DO UPDATE SET score = s.score + EXCLUDED.score
            )
            SELECT count(*)::int FROM changes
            """);
        apply.Parameters.Add(new NpgsqlParameter { Value = kinds });
        apply.Parameters.Add(new NpgsqlParameter { Value = ids });
        apply.Parameters.Add(new NpgsqlParameter { Value = users });
        apply.Parameters.Add(new NpgsqlParameter { Value = values });
        apply.Parameters.Add(new NpgsqlParameter { Value = votes.Select(v => v.PostId).ToArray() });
        apply.Parameters.Add(new NpgsqlParameter { Value = now });

        // Один сетевой обмен. Без барьеров ошибок NpgsqlBatch выполняется в общей транзакции.
        await Database.OpenConnectionAsync(cancellationToken);
        try
        {
            await using var batch = ((NpgsqlConnection)Database.GetDbConnection()).CreateBatch();
            batch.BatchCommands.Add(acquire);
            batch.BatchCommands.Add(apply);
            await using var reader = await batch.ExecuteReaderAsync(cancellationToken);
            if (!await reader.NextResultAsync(cancellationToken) || !await reader.ReadAsync(cancellationToken))
                throw new InvalidOperationException("Не получен результат записи голосов.");
            var changed = reader.GetInt32(0);
            await reader.NextResultAsync(cancellationToken);
            return changed;
        }
        finally
        {
            await Database.CloseConnectionAsync();
        }
    }

    protected override void OnModelCreating(ModelBuilder modelBuilder)
    {
        var score = modelBuilder.Entity<VoteScore>();
        score.ToTable("scores", "voting");
        score.HasKey(row => new { row.Kind, row.TargetId }).HasName("pk_scores");
        score.Property(row => row.Kind).HasColumnName("kind");
        score.Property(row => row.TargetId).HasColumnName("target_id");
        score.Property(row => row.Score).HasColumnName("score");

        var vote = modelBuilder.Entity<Vote>();
        vote.ToTable("votes", "voting");
        vote.HasKey(row => new { row.Kind, row.TargetId, row.UserId }).HasName("pk_votes");
        vote.Property(row => row.Kind).HasColumnName("kind");
        vote.Property(row => row.TargetId).HasColumnName("target_id");
        vote.Property(row => row.UserId).HasColumnName("user_id");
        vote.Property(row => row.Value).HasColumnName("value");
        vote.HasOne<VoteScore>().WithMany().HasForeignKey(row => new { row.Kind, row.TargetId })
            .OnDelete(DeleteBehavior.NoAction).HasConstraintName("fk_votes_score");
    }
}
