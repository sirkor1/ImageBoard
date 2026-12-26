using ImageBoard.Modules.Identity.Contracts;
using ImageBoard.Modules.Users.Contracts;
using ImageBoard.Modules.Users.Features.Profiles;
using ImageBoard.Modules.Users.Persistence;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Users;

public static class UsersModule
{
    public static void AddUsersModule(this IServiceCollection services, string? connectionString)
    {
        services.AddDbContext<UsersDbContext>(options => options.UseNpgsql(connectionString,
            string.IsNullOrWhiteSpace(connectionString) ? null :
                postgres => postgres.ConfigureDataSource(source => source.Name = "imageboard.modules")));
        services.AddScoped(provider => new UserProfiles(provider.GetRequiredService<UsersDbContext>(),
            provider.GetRequiredService<IAccountDirectory>(), provider.GetRequiredService<OperationObserver>(),
            provider.GetRequiredService<ILogger<UserProfiles>>()));
        services.AddScoped<IPublicProfiles>(provider => provider.GetRequiredService<UserProfiles>());
    }
}
