using ImageBoard.Modules.Moderation.Features;
using ImageBoard.Modules.Moderation.Persistence;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;

namespace ImageBoard.Modules.Moderation;

public static class ModerationModule
{
    public static void AddModerationModule(this IServiceCollection services,
        Action<IServiceProvider, DbContextOptionsBuilder> configureDatabase)
    {
        services.AddDbContext<ModerationDbContext>(configureDatabase);
        services.AddScoped<IReportService, ReportService>();
    }
}
