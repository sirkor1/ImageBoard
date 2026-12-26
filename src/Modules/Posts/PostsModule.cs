using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Modules.Posts.Features;
using ImageBoard.Modules.Posts.Persistence;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;

namespace ImageBoard.Modules.Posts;

public static class PostsModule
{
    public static void AddPostsModule(this IServiceCollection services, string? connectionString)
    {
        services.AddDbContext<PostsDbContext>(options => options.UseNpgsql(connectionString,
            string.IsNullOrWhiteSpace(connectionString) ? null :
                postgres => postgres.ConfigureDataSource(source => source.Name = "imageboard.modules")));
        services.AddScoped<IPostService, PostService>();
        services.AddScoped<IPublicPosts, PostService>();
    }
}
