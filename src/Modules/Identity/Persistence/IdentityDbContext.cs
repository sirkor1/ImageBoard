using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Identity.Persistence;

internal sealed class IdentityDbContext(DbContextOptions<IdentityDbContext> options) : DbContext(options)
{
    internal const string Schema = "identity";
    internal const string UniqueUsernameIndex = "ux_accounts_normalized_username";

    public DbSet<Account> Accounts => Set<Account>();

    protected override void OnModelCreating(ModelBuilder modelBuilder)
    {
        var account = modelBuilder.Entity<Account>();
        account.ToTable("accounts", Schema);
        account.HasKey(x => x.Id).HasName("pk_accounts");
        account.Property(x => x.Id).HasColumnName("id").ValueGeneratedNever();
        account.Property(x => x.Username).HasColumnName("username").HasMaxLength(32);
        account.Property(x => x.NormalizedUsername).HasColumnName("normalized_username").HasMaxLength(32).UseCollation("C");
        account.Property(x => x.PasswordHash).HasColumnName("password_hash");
        account.HasIndex(x => x.NormalizedUsername).IsUnique().HasDatabaseName(UniqueUsernameIndex);
    }
}
