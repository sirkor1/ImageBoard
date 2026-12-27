using ImageBoard.Modules.Communities.Domain;
using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Communities.Persistence;

internal sealed class CommunitiesDbContext(DbContextOptions<CommunitiesDbContext> options) : DbContext(options)
{
    internal const string UniqueNameIndex = "ux_communities_normalized_name";

    public DbSet<Community> Communities => Set<Community>();
    public DbSet<Membership> Memberships => Set<Membership>();

    protected override void OnModelCreating(ModelBuilder modelBuilder)
    {
        var community = modelBuilder.Entity<Community>();
        community.ToTable("communities", "communities");
        community.HasKey(row => row.Id).HasName("pk_communities");
        community.Property(row => row.Id).HasColumnName("id").ValueGeneratedNever();
        community.Property(row => row.Name).HasColumnName("name").HasMaxLength(CommunityLimits.NameMaxLength);
        community.Property(row => row.NormalizedName).HasColumnName("normalized_name").UseCollation("C");
        community.HasIndex(row => row.NormalizedName).IsUnique().HasDatabaseName(UniqueNameIndex);
        community.Property(row => row.Rules).HasColumnName("rules").HasMaxLength(CommunityLimits.RulesMaxLength);

        var membership = modelBuilder.Entity<Membership>();
        membership.ToTable("memberships", "communities");
        membership.HasKey(row => new { row.CommunityId, row.UserId }).HasName("pk_memberships");
        membership.HasIndex(row => new { row.UserId, row.CommunityId })
            .HasDatabaseName("ix_memberships_user_community");
        membership.Property(row => row.CommunityId).HasColumnName("community_id");
        membership.Property(row => row.UserId).HasColumnName("user_id");
        membership.Property(row => row.Role).HasColumnName("role");
        membership.HasOne<Community>().WithMany().HasForeignKey(row => row.CommunityId)
            .OnDelete(DeleteBehavior.NoAction).HasConstraintName("fk_memberships_communities");
    }
}

internal sealed class Community
{
    public required Guid Id { get; init; }
    public required string Name { get; init; }
    public required string NormalizedName { get; init; }
    public required string Rules { get; init; }
}

internal sealed class Membership
{
    public required Guid CommunityId { get; init; }
    public required Guid UserId { get; init; }
    public required string Role { get; init; }
}
