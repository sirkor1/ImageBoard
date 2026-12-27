using ImageBoard.Modules.Identity.Contracts;
using ImageBoard.Modules.Users.Contracts;
using ImageBoard.Modules.Users.Features.IgnoredTags;
using ImageBoard.Modules.Users.Features.Profiles;
using ImageBoard.Modules.Users.Persistence;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Users;

public static class UsersModule
{
    public static void AddUsersModule(this IServiceCollection services,
        Action<IServiceProvider, DbContextOptionsBuilder> configureDatabase)
    {
        services.AddDbContext<UsersDbContext>(configureDatabase);
        services.AddScoped(provider => new UserProfiles(provider.GetRequiredService<UsersDbContext>(),
            provider.GetRequiredService<IAccountDirectory>(), provider.GetRequiredService<OperationObserver>(),
            provider.GetRequiredService<ILogger<UserProfiles>>()));
        services.AddScoped(provider => new IgnoredTagService(provider.GetRequiredService<UsersDbContext>(),
            provider.GetRequiredService<NormalizeTag>(), provider.GetRequiredService<OperationObserver>(),
            provider.GetRequiredService<ILogger<IgnoredTagService>>()));
        services.AddScoped<IIgnoredTags>(provider => provider.GetRequiredService<IgnoredTagService>());
        services.AddScoped<IPublicProfiles>(provider => provider.GetRequiredService<UserProfiles>());
    }
}
