using ImageBoard.Modules.Comments.Contracts;
using ImageBoard.Modules.Comments.Features;
using ImageBoard.Modules.Comments.Persistence;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;

namespace ImageBoard.Modules.Comments;

public static class CommentsModule
{
    public static void AddCommentsModule(this IServiceCollection services, string? connectionString)
    {
        services.AddDbContext<CommentsDbContext>(options => options.UseNpgsql(connectionString,
            string.IsNullOrWhiteSpace(connectionString) ? null :
                postgres => postgres.ConfigureDataSource(source => source.Name = "imageboard.modules")));
        services.AddDataProtection();
        services.AddScoped<ICommentService, CommentService>();
        services.AddScoped<ICommentModeration, CommentService>();
    }
}
