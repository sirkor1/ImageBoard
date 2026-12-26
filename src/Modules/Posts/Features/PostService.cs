using ImageBoard.Modules.Communities.Contracts;
using ImageBoard.Modules.Posts.Persistence;
using ImageBoard.Modules.Users.Contracts;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Posts.Features;

public interface IPostService
{
    Task<Guid?> CreateAsync(Guid authorId, CreatePostRequest request, CancellationToken cancellationToken);
    Task<PostResponse?> GetAsync(Guid id, CancellationToken cancellationToken);
}

internal sealed class PostService(
    PostsDbContext database,
    ICommunityPermissions permissions,
    IPublicCommunities communities,
    IPublicProfiles profiles,
    TimeProvider clock,
    OperationObserver observer,
    ILogger<PostService> logger) : IPostService
{
    public async Task<Guid?> CreateAsync(Guid authorId, CreatePostRequest request, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(PostOperation.Create.TelemetryName());
        if (!await permissions.CanPublishAsync(request.CommunityId, authorId, cancellationToken))
        {
            var reason = PostRejection.PublishingDenied.TelemetryName();
            operation.Rejected(reason);
            TelemetryGuard.Write((logger, reason), static entry => entry.logger.PostPublishingDenied(entry.reason));
            return null;
        }

        var post = new Post
        {
            Id = Guid.NewGuid(),
            AuthorId = authorId,
            CommunityId = request.CommunityId,
            Text = request.Text.Trim(),
            PublishedAt = clock.GetUtcNow()
        };
        database.Posts.Add(post);
        await database.SaveChangesAsync(cancellationToken);

        operation.Success();
        TelemetryGuard.Write(logger, static log => log.PostPublished());
        return post.Id;
    }

    public async Task<PostResponse?> GetAsync(Guid id, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(PostOperation.Get.TelemetryName());
        // В MVP публичный пост виден всем, скрытый недоступен даже автору.
        var post = await database.Posts.AsNoTracking()
            .SingleOrDefaultAsync(row => row.Id == id && !row.IsHidden, cancellationToken);
        if (post is null ||
            await communities.GetSummaryAsync(post.CommunityId, cancellationToken) is not { } community ||
            await profiles.GetAsync(post.AuthorId, cancellationToken) is not { } author)
        {
            operation.Rejected(PostRejection.NotFound.TelemetryName());
            return null;
        }

        operation.Success();
        return new(post.Id, post.Text, post.PublishedAt, new(author.UserId, author.DisplayName), community);
    }
}
