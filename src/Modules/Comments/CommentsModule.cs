using ImageBoard.Modules.Comments.Contracts;
using ImageBoard.Modules.Comments.Features;
using ImageBoard.Modules.Comments.Persistence;
using ImageBoard.Modules.ReadingHistory.Contracts;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;

namespace ImageBoard.Modules.Comments;

public static class CommentsModule
{
    public static void AddCommentsModule(this IServiceCollection services,
        Action<IServiceProvider, DbContextOptionsBuilder> configureDatabase)
    {
        services.AddDbContext<CommentsDbContext>(configureDatabase);
        services.AddScoped<IPostEngagements, CommentsEngagements>();
        services.AddDataProtection();
        services.AddScoped<ICommentService, CommentService>();
        services.AddScoped<ICommentModeration, CommentService>();
        services.AddScoped<IPublicComments, CommentService>();
    }
}
