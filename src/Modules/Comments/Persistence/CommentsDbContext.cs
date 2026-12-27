using ImageBoard.Modules.Comments.Domain;
using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Comments.Persistence;

internal sealed class CommentsDbContext(DbContextOptions<CommentsDbContext> options) : DbContext(options)
{
    public DbSet<Comment> Comments => Set<Comment>();

    protected override void OnModelCreating(ModelBuilder modelBuilder)
    {
        var comment = modelBuilder.Entity<Comment>();
        comment.ToTable("comments", "comments");
        comment.HasKey(row => row.Id).HasName("pk_comments");
        comment.HasAlternateKey(row => new { row.PostId, row.Id }).HasName("uq_comments_post_id");
        comment.Property(row => row.Id).HasColumnName("id").ValueGeneratedNever();
        comment.Property(row => row.PostId).HasColumnName("post_id");
        comment.Property(row => row.ParentId).HasColumnName("parent_id");
        comment.Property(row => row.AuthorId).HasColumnName("author_id");
        comment.Property(row => row.Text).HasColumnName("text").HasMaxLength(CommentLimits.TextMaxLength);
        comment.Property(row => row.CreatedAt).HasColumnName("created_at");
        comment.Property(row => row.Depth).HasColumnName("depth");
        comment.Property(row => row.LegacyDepth).HasColumnName("legacy_depth");
        comment.Property(row => row.Status).HasColumnName("status").HasConversion<short>();
        comment.HasOne<Comment>().WithMany()
            .HasForeignKey(row => new { row.PostId, row.ParentId })
            .HasPrincipalKey(row => new { row.PostId, row.Id })
            .OnDelete(DeleteBehavior.NoAction).HasConstraintName("fk_comments_parent");
        comment.HasIndex(row => new { row.PostId, row.ParentId, row.CreatedAt, row.Id })
            .HasDatabaseName("ix_comments_post_parent_created");
        comment.HasIndex(row => new { row.PostId, row.CreatedAt, row.Id }).HasDatabaseName("ix_comments_post_created");
    }
}

internal sealed class Comment
{
    public required Guid Id { get; init; }
    public required Guid PostId { get; init; }
    public required Guid? ParentId { get; init; }
    public required Guid AuthorId { get; init; }
    public required string Text { get; init; }
    public required short Depth { get; init; }
    public int? LegacyDepth { get; init; }
    public required CommentStatus Status { get; init; }
    public required DateTimeOffset CreatedAt { get; init; }
}
