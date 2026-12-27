using ImageBoard.Modules.Voting.Domain;
using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Voting.Persistence;

internal sealed class VotingDbContext(DbContextOptions<VotingDbContext> options) : DbContext(options)
{
    public DbSet<Vote> Votes => Set<Vote>();
    public DbSet<VoteScore> Scores => Set<VoteScore>();

    internal async Task<int> ApplyAsync(List<VoteInput> votes, CancellationToken cancellationToken)
    {
        var kinds = votes.Select(v => v.Kind).ToArray();
        var ids = votes.Select(v => v.Id).ToArray();
        var users = votes.Select(v => v.UserId).ToArray();
        var values = votes.Select(v => v.Value).ToArray();

        // PostgreSQL 18 возвращает фактический прежний выбор после ожидания конкурентной записи.
        // Вход уникален по ключу голоса. Для каждой цели выполняем одно приращение в той же команде.
        var counts = await Database.SqlQuery<int>($"""
            WITH inputs AS (
                SELECT * FROM unnest({kinds}, {ids}, {users}, {values}) AS i(kind, target_id, user_id, value)
            ), chosen AS (
                INSERT INTO voting.votes AS v (kind, target_id, user_id, value)
                SELECT * FROM inputs WHERE value <> 0 ORDER BY kind, target_id, user_id
                ON CONFLICT (kind, target_id, user_id) DO UPDATE SET value = EXCLUDED.value
                WHERE v.value <> EXCLUDED.value
                RETURNING kind, target_id, NEW.value - COALESCE(OLD.value, 0) AS delta
            ), cancelled AS (
                DELETE FROM voting.votes AS v USING inputs AS i
                WHERE i.value = 0 AND (v.kind, v.target_id, v.user_id) = (i.kind, i.target_id, i.user_id)
                RETURNING v.kind, v.target_id, -v.value AS delta
            ), changes AS (
                SELECT * FROM chosen UNION ALL SELECT * FROM cancelled
            ), totals AS (
                INSERT INTO voting.scores AS s (kind, target_id, score)
                SELECT kind, target_id, sum(delta) FROM changes
                GROUP BY kind, target_id ORDER BY kind, target_id
                ON CONFLICT (kind, target_id) DO UPDATE SET score = s.score + EXCLUDED.score
            )
            SELECT count(*)::int AS "Value" FROM changes
            """).ToArrayAsync(cancellationToken);
        return counts.Single();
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
