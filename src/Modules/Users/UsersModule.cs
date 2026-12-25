using ImageBoard.Modules.Identity.Contracts;
using ImageBoard.Modules.Users.Contracts;
using ImageBoard.Modules.Users.Features.Profiles;
using ImageBoard.Modules.Users.Persistence;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;

namespace ImageBoard.Modules.Users;

public static class UsersModule
{
    public static void AddUsersModule(this IServiceCollection services, string? connectionString)
    {
        services.AddDbContext<UsersDbContext>(options => options.UseNpgsql(connectionString));
        services.AddScoped(provider => new UserProfiles(provider.GetRequiredService<UsersDbContext>(),
            provider.GetRequiredService<IAccountDirectory>()));
        services.AddScoped<IPublicProfiles>(provider => provider.GetRequiredService<UserProfiles>());
    }
}
