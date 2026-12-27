using ImageBoard.Modules.Posts.Domain;
using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Posts.Persistence;

internal sealed class PostsDbContext(DbContextOptions<PostsDbContext> options) : DbContext(options)
{
    public DbSet<Post> Posts => Set<Post>();

    protected override void OnModelCreating(ModelBuilder modelBuilder)
    {
        var post = modelBuilder.Entity<Post>();
        post.ToTable("posts", "posts");
        post.HasKey(row => row.Id).HasName("pk_posts");
        post.Property(row => row.Id).HasColumnName("id").ValueGeneratedNever();
        post.Property(row => row.AuthorId).HasColumnName("author_id");
        post.Property(row => row.CommunityId).HasColumnName("community_id");
        post.Property(row => row.Text).HasColumnName("text").HasMaxLength(PostLimits.TextMaxLength);
        post.Property(row => row.PublishedAt).HasColumnName("published_at");
        post.Property(row => row.IsHidden).HasColumnName("is_hidden");
        post.Property<ulong>("CreatedXid").HasColumnName("created_xid")
            .HasColumnType("xid8").HasDefaultValueSql("pg_current_xact_id()");
        post.HasIndex(row => new { row.PublishedAt, row.Id })
            .IsDescending().HasFilter("NOT is_hidden").HasDatabaseName("ix_posts_fresh");
        post.HasIndex(row => new { row.AuthorId, row.PublishedAt, row.Id })
            .IsDescending(false, true, true).HasFilter("NOT is_hidden")
            .HasDatabaseName("ix_posts_author");
        post.HasIndex(row => new { row.CommunityId, row.PublishedAt, row.Id })
            .IsDescending(false, true, true).HasFilter("NOT is_hidden AND community_id IS NOT NULL")
            .HasDatabaseName("ix_posts_community");
    }
}

internal sealed class Post
{
    public required Guid Id { get; init; }
    public required Guid AuthorId { get; init; }
    public required Guid? CommunityId { get; init; }
    public required string Text { get; init; }
    public required DateTimeOffset PublishedAt { get; init; }
    public bool IsHidden { get; init; }
}
