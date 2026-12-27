using ImageBoard.Modules.Users.Domain;
using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Users.Persistence;

internal sealed class UsersDbContext(DbContextOptions<UsersDbContext> options) : DbContext(options)
{
    public DbSet<Profile> Profiles => Set<Profile>();

    protected override void OnModelCreating(ModelBuilder modelBuilder)
    {
        var profile = modelBuilder.Entity<Profile>();
        profile.ToTable("profiles", "users");
        profile.HasKey(row => row.UserId).HasName("pk_profiles");
        profile.Property(row => row.UserId).HasColumnName("user_id").ValueGeneratedNever();
        profile.Property(row => row.DisplayName).HasColumnName("display_name").HasMaxLength(ProfileLimits.DisplayNameMaxLength);
        profile.Property(row => row.Bio).HasColumnName("bio").HasMaxLength(ProfileLimits.BioMaxLength);
    }
}

internal sealed class Profile
{
    public Guid UserId { get; init; }
    public string? DisplayName { get; init; }
    public string? Bio { get; init; }
}
