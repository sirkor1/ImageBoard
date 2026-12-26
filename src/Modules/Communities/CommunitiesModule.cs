using ImageBoard.Modules.Communities.Contracts;
using ImageBoard.Modules.Communities.Features;
using ImageBoard.Modules.Communities.Persistence;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Communities;

public static class CommunitiesModule
{
    public static void AddCommunitiesModule(this IServiceCollection services, string? connectionString)
    {
        services.AddDbContext<CommunitiesDbContext>(options => options.UseNpgsql(connectionString,
            string.IsNullOrWhiteSpace(connectionString) ? null :
                postgres => postgres.ConfigureDataSource(source => source.Name = "imageboard.modules")));
        services.AddScoped(provider => new CommunityService(provider.GetRequiredService<CommunitiesDbContext>(),
            provider.GetRequiredService<OperationObserver>(), provider.GetRequiredService<ILogger<CommunityService>>()));
        services.AddScoped(provider => new MembershipService(provider.GetRequiredService<CommunitiesDbContext>(),
            provider.GetRequiredService<OperationObserver>(), provider.GetRequiredService<ILogger<MembershipService>>()));
        services.AddScoped<IPublicCommunities>(provider => provider.GetRequiredService<CommunityService>());
        services.AddScoped<ICommunityPermissions>(provider => provider.GetRequiredService<MembershipService>());
    }
}
