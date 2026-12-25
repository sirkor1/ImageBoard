using ImageBoard.Modules.Communities.Features;
using ImageBoard.Modules.Communities.Persistence;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;

namespace ImageBoard.Modules.Communities;

public static class CommunitiesModule
{
    public static void AddCommunitiesModule(this IServiceCollection services, string? connectionString)
    {
        services.AddDbContext<CommunitiesDbContext>(options => options.UseNpgsql(connectionString));
        services.AddScoped(provider => new CommunityService(provider.GetRequiredService<CommunitiesDbContext>()));
    }
}
