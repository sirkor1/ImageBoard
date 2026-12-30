using System.Threading.Channels;
using ImageBoard.Modules.Voting.Contracts;
using ImageBoard.Modules.Voting.Domain;
using ImageBoard.Modules.Voting.Features;
using ImageBoard.Modules.Voting.Persistence;
using ImageBoard.Modules.ReadingHistory.Contracts;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection.Extensions;
using Microsoft.Extensions.DependencyInjection;

namespace ImageBoard.Modules.Voting;

public static class VotingModule
{
    public static void AddVotingModule(this IServiceCollection services,
        Action<IServiceProvider, DbContextOptionsBuilder> configureDatabase, bool startWorker = true)
    {
        services.AddDbContext<VotingDbContext>(configureDatabase);
        services.AddScoped<IPostEngagements, VotingEngagements>();
        services.TryAddSingleton(TimeProvider.System);
        services.AddScoped<VotingService>();
        services.AddScoped<IVotingService>(provider => provider.GetRequiredService<VotingService>());
        services.AddScoped<IPostScores, PostScores>();
        services.AddSingleton(Channel.CreateBounded<VoteInput>(new BoundedChannelOptions(1024)
        {
            SingleReader = true,
            FullMode = BoundedChannelFullMode.Wait
        }));
        services.AddSingleton<IVoteQueue, VoteQueue>();
        if (startWorker)
            services.AddHostedService<VoteWorker>();
    }
}
