using ImageBoard.Modules.Feed.Features;
using Microsoft.Extensions.DependencyInjection;

namespace ImageBoard.Modules.Feed;

public static class FeedModule
{
    public static void AddFeedModule(this IServiceCollection services)
    {
        services.AddDataProtection();
        services.AddSingleton<FeedMetrics>();
        services.AddScoped<FeedExclusions>();
        services.AddScoped<IFreshFeed, FreshFeed>();
        services.AddSingleton<HotSnapshots>();
        services.AddScoped<IHotFeed, HotFeed>();
    }
}
