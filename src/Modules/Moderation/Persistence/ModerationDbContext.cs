using ImageBoard.Modules.Moderation.Persistence.Entities;
using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Moderation.Persistence;

internal sealed class ModerationDbContext(DbContextOptions<ModerationDbContext> options) : DbContext(options)
{
    internal DbSet<Report> Reports => Set<Report>();

    protected override void OnModelCreating(ModelBuilder modelBuilder)
    {
        var report = modelBuilder.Entity<Report>();
        report.ToTable("reports", "moderation");
        report.HasKey(row => row.Id).HasName("pk_reports");
        report.Property(row => row.Id).HasColumnName("id").ValueGeneratedNever();
        report.Property(row => row.ReporterId).HasColumnName("reporter_id");
        report.Property(row => row.TargetType).HasColumnName("target_type");
        report.Property(row => row.TargetId).HasColumnName("target_id");
        report.Property(row => row.PostId).HasColumnName("post_id");
        report.Property(row => row.Reason).HasColumnName("reason");
        report.Property(row => row.Status).HasColumnName("status");
        report.Property(row => row.CreatedAt).HasColumnName("created_at");
        report.HasIndex(row => new { row.ReporterId, row.TargetType, row.TargetId })
            .IsUnique().HasFilter("status = 'pending'::text").HasDatabaseName("ux_reports_pending_target");
        report.HasIndex(row => new { row.CreatedAt, row.Id })
            .HasFilter("status = 'pending'::text").HasDatabaseName("ix_reports_queue");
    }
}
