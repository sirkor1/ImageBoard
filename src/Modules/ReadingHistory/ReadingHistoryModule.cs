using System.Threading.Channels;
using ImageBoard.Modules.ReadingHistory.Contracts;
using ImageBoard.Modules.ReadingHistory.Features;
using ImageBoard.Modules.ReadingHistory.Persistence;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;

namespace ImageBoard.Modules.ReadingHistory;

public static class ReadingHistoryModule
{
    public static void AddReadingHistoryModule(this IServiceCollection services,
        Action<IServiceProvider, DbContextOptionsBuilder> configureDatabase, bool startWorker = true)
    {
        services.AddDbContext<ReadingHistoryDbContext>(configureDatabase);
        services.AddSingleton(Channel.CreateBounded<Guid>(new BoundedChannelOptions(256) { SingleReader = true }));
        if (startWorker)
            services.AddHostedService<EngagementWorker>();
        services.AddScoped<PendingEngagements>();
        services.AddScoped<ReadingHistoryService>();
        services.AddScoped<IReadingHistory>(provider => provider.GetRequiredService<ReadingHistoryService>());
        services.AddScoped<ISeenPosts>(provider => provider.GetRequiredService<ReadingHistoryService>());
    }
}
