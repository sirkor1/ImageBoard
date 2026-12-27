using ImageBoard.Modules.Users.Contracts;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;
using Npgsql;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
[Trait("Category", "Docker")]
public sealed class ModuleSqlTests(IdentityPostgresFixture fixture) : IClassFixture<IdentityPostgresFixture>
{
    [Fact]
    public async Task IdentityCannotReadOrWriteUsersEvenWithParameters()
    {
        using var scope = fixture.Services.CreateScope();
        var database = ModuleDatabases.Resolve(scope.ServiceProvider, "identity");
        var account = database.Model.GetEntityTypes().Single(e => e.GetTableName() == "accounts");
        var id = Guid.NewGuid();
        var method = typeof(ModuleSqlTests).GetMethod(nameof(ReadAsync),
            System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Static)!;
        await DeniedAsync(database, () => (Task)method.MakeGenericMethod(account.ClrType)
            .Invoke(null, [database, id])!);
        await DeniedAsync(database, () => database.Database.ExecuteSqlInterpolatedAsync(
            $"INSERT INTO users.profiles (user_id, bio) VALUES ({id}, {"PrivateMarker"})"));
        fixture.Telemetry.AssertNoLeaks("PrivateMarker", id.ToString(), "db.query.text", "db.statement",
            "JOIN users.profiles", "INSERT INTO users.profiles");
    }

    private static Task ReadAsync<TEntity>(DbContext database, Guid id) where TEntity : class =>
        database.Set<TEntity>().FromSql($"""
            SELECT a.* FROM identity.accounts a
            JOIN users.profiles p ON p.user_id = a.id WHERE a.id = {id}
            """).ToListAsync();

    private static async Task DeniedAsync(DbContext database, Func<Task> command)
    {
        var error = await Record.ExceptionAsync(command);
        Assert.True(error is PostgresException { SqlState: PostgresErrorCodes.InsufficientPrivilege },
            $"{database.GetType().Name}: ожидался запрет чужой схемы (42501), получено {error?.GetType().Name ?? "успешное выполнение"}.");
    }

    [Fact]
    public async Task OwnTablesSystemFunctionsAndNeighbourContractAreAvailable()
    {
        using var scope = fixture.Services.CreateScope();
        var services = scope.ServiceProvider;
        foreach (var schema in ModuleDatabases.Schemas)
        {
            var database = ModuleDatabases.Resolve(services, schema);
            var allowed = await database.Database.SqlQuery<bool>($"""
                SELECT has_schema_privilege(current_user, {schema}, 'USAGE') AS "Value"
                """).SingleAsync();
            Assert.True(allowed, schema);
            foreach (var foreign in ModuleDatabases.Schemas.Except([schema]))
            {
                Assert.False(await database.Database.SqlQuery<bool>($"""
                    SELECT has_schema_privilege(current_user, {foreign}, 'USAGE') AS "Value"
                    """).SingleAsync(), $"{database.GetType().Name} → {foreign}");
            }
        }

        var accounts = ModuleDatabases.Resolve(services, "identity");
        var id = Guid.NewGuid();
        await accounts.Database.ExecuteSqlInterpolatedAsync($"""
            INSERT INTO identity.accounts(id, username, normalized_username, password_hash)
            VALUES ({id}, 'Reader', 'READER', 'dummy')
            """);
        var profiles = services.GetRequiredService<IPublicProfiles>();
        Assert.Equal("Reader", (await profiles.GetAsync(id, default))?.DisplayName);
    }
}
