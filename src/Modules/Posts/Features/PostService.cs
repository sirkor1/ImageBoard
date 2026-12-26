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
    Task<PersonalPostResponse[]?> ListPersonalAsync(Guid authorId, CancellationToken cancellationToken);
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
        if (request.CommunityId is { } communityId &&
            !await permissions.CanPublishAsync(communityId, authorId, cancellationToken))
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
        var post = await VisiblePosts.SingleOrDefaultAsync(row => row.Id == id, cancellationToken);
        var community = post?.CommunityId is { } communityId
            ? await communities.GetSummaryAsync(communityId, cancellationToken)
            : null;
        if (post is null || (post.CommunityId.HasValue && community is null) ||
            await profiles.GetAsync(post.AuthorId, cancellationToken) is not { } author)
        {
            operation.Rejected(PostRejection.NotFound.TelemetryName());
            return null;
        }

        operation.Success();
        return new(post.Id, post.Text, post.PublishedAt, new(author.UserId, author.DisplayName), community);
    }

    public async Task<PersonalPostResponse[]?> ListPersonalAsync(Guid authorId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(PostOperation.ListPersonal.TelemetryName());
        if (await profiles.GetAsync(authorId, cancellationToken) is null)
        {
            operation.Rejected(PostRejection.NotFound.TelemetryName());
            return null;
        }

        var posts = await VisiblePosts.Where(row => row.AuthorId == authorId && row.CommunityId == null)
            .OrderByDescending(row => row.PublishedAt).ThenByDescending(row => row.Id)
            .Take(10)
            .Select(row => new PersonalPostResponse(row.Id, row.Text.Substring(0, 160), row.PublishedAt))
            .ToArrayAsync(cancellationToken);
        operation.Success();
        return posts;
    }

    // В MVP скрытый пост недоступен всем, включая автора.
    private IQueryable<Post> VisiblePosts => database.Posts.AsNoTracking().Where(row => !row.IsHidden);
}
