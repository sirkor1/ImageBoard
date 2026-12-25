using ImageBoard.Modules.Identity.Features.RegisterAccount;
using ImageBoard.Modules.Identity.Persistence;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;

namespace ImageBoard.Modules.Identity;

public static class IdentityModule
{
    public static void AddIdentityModule(this IServiceCollection services, string? connectionString)
    {
        services.AddDbContext<IdentityDbContext>(options => options.UseNpgsql(
            connectionString,
            postgres => postgres.MigrationsHistoryTable("__EFMigrationsHistory", IdentityDbContext.Schema)));
        services.Configure<PasswordHasherOptions>(options => options.IterationCount = 220_000);
        services.AddScoped<IPasswordHasher<Account>, PasswordHasher<Account>>();
    }

    public static void MapIdentityEndpoints(this WebApplication app) => RegisterAccountEndpoint.Map(app);

    public static async Task MigrateIdentityAsync(this IServiceProvider services, CancellationToken cancellationToken)
    {
        await using var scope = services.CreateAsyncScope();
        var database = scope.ServiceProvider.GetRequiredService<IdentityDbContext>();
        await database.Database.MigrateAsync(cancellationToken);
    }
}
