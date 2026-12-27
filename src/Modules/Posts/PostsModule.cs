using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Modules.Posts.Features;
using ImageBoard.Modules.Posts.Persistence;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;

namespace ImageBoard.Modules.Posts;

public static class PostsModule
{
    public static void AddPostsModule(this IServiceCollection services,
        Action<IServiceProvider, DbContextOptionsBuilder> configureDatabase)
    {
        services.AddDbContext<PostsDbContext>(configureDatabase);
        services.AddScoped<IPostModeration, PostModeration>();
        services.AddScoped<IPostService, PostService>();
        services.AddScoped<IPublicPosts, PostService>();
    }
}
