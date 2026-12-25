using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Identity.Persistence;

internal sealed class IdentityDbContext(DbContextOptions<IdentityDbContext> options) : DbContext(options)
{
    internal const string Schema = "identity";
    internal const string UniqueUsernameIndex = "ux_accounts_normalized_username";

    public DbSet<Account> Accounts => Set<Account>();
    public DbSet<AccountSession> Sessions => Set<AccountSession>();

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

        var session = modelBuilder.Entity<AccountSession>();
        session.ToTable("sessions", Schema);
        session.HasKey(x => x.Id).HasName("pk_sessions");
        session.Property(x => x.Id).HasColumnName("id").ValueGeneratedNever();
        session.Property(x => x.AccountId).HasColumnName("account_id");
        session.Property(x => x.ExpiresAt).HasColumnName("expires_at");
        session.HasOne<Account>().WithMany().HasForeignKey(x => x.AccountId)
            .OnDelete(DeleteBehavior.Cascade).HasConstraintName("fk_sessions_accounts");
        session.HasIndex(x => x.AccountId).HasDatabaseName("ix_sessions_account_id");
    }
}
