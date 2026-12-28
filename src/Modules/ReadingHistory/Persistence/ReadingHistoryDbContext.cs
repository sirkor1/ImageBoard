using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.ReadingHistory.Persistence;

internal sealed class ReadingHistoryDbContext(DbContextOptions<ReadingHistoryDbContext> options) : DbContext(options)
{
    internal DbSet<ReadingMark> Marks => Set<ReadingMark>();

    protected override void OnModelCreating(ModelBuilder modelBuilder)
    {
        var mark = modelBuilder.Entity<ReadingMark>();
        mark.ToTable("marks", "reading_history");
        mark.HasKey(row => new { row.UserId, row.PostId }).HasName("pk_marks");
        mark.Property(row => row.UserId).HasColumnName("user_id");
        mark.Property(row => row.PostId).HasColumnName("post_id");
        mark.Property(row => row.ViewedAt).HasColumnName("viewed_at");
        mark.HasIndex(row => new { row.UserId, row.ViewedAt, row.PostId })
            .IsDescending(false, true, true).HasFilter("viewed_at IS NOT NULL").HasDatabaseName("ix_marks_recent");
    }

    internal Task<int> MergeAsync(Guid userId, Guid[] ids, DateTimeOffset?[] times, CancellationToken token) =>
        Database.ExecuteSqlInterpolatedAsync($"""
            INSERT INTO reading_history.marks AS m (user_id, post_id, viewed_at)
            SELECT {userId}, post_id, max(viewed_at)
            FROM unnest({ids}::uuid[], {times}::timestamptz[]) AS incoming(post_id, viewed_at)
            GROUP BY post_id ORDER BY post_id
            ON CONFLICT (user_id, post_id) DO UPDATE SET viewed_at = EXCLUDED.viewed_at
            WHERE EXCLUDED.viewed_at IS NOT NULL
              AND (m.viewed_at IS NULL OR EXCLUDED.viewed_at > m.viewed_at)
            """, token);
}
