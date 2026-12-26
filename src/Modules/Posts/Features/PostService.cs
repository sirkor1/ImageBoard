using ImageBoard.Modules.Communities.Contracts;
using ImageBoard.Modules.Posts.Persistence;
using ImageBoard.Modules.Users.Contracts;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Posts.Features;

public sealed record PostCursor(DateTimeOffset PublishedAt, Guid Id);

public interface IPostService
{
    Task<Guid?> CreateAsync(Guid authorId, CreatePostRequest request, CancellationToken cancellationToken);
    Task<PostResponse?> GetAsync(Guid id, CancellationToken cancellationToken);
    Task<AuthorPostsPage?> ListAuthorAsync(Guid authorId, PostCursor? before, CancellationToken cancellationToken);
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

    public async Task<AuthorPostsPage?> ListAuthorAsync(
        Guid authorId, PostCursor? before, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(PostOperation.ListAuthor.TelemetryName());
        if (await profiles.GetAsync(authorId, cancellationToken) is null)
        {
            operation.Rejected(PostRejection.NotFound.TelemetryName());
            return null;
        }

        var page = await ReadPageAsync(authorId, before, cancellationToken);
        operation.Success();
        return page;
    }

    private async Task<AuthorPostsPage> ReadPageAsync(Guid authorId, PostCursor? before, CancellationToken cancellationToken)
    {
        const int pageSize = 10;
        var items = new List<AuthorPost>(pageSize);
        while (true)
        {
            var query = VisiblePosts.Where(row => row.AuthorId == authorId);
            if (before is not null)
            {
                query = query.Where(row => EF.Functions.LessThan(
                    ValueTuple.Create(row.PublishedAt, row.Id), ValueTuple.Create(before.PublishedAt, before.Id)));
            }

            var rows = await query.OrderByDescending(row => row.PublishedAt).ThenByDescending(row => row.Id)
                .Take(pageSize + 1)
                .Select(row => new { row.Id, row.PublishedAt, row.CommunityId, Preview = row.Text.Substring(0, 160) })
                .ToArrayAsync(cancellationToken);
            var ids = rows.Select(row => row.CommunityId).OfType<Guid>().Distinct().ToArray();
            var summaries = ids.Length == 0 ? null : await communities.GetSummariesAsync(ids, cancellationToken);
            foreach (var row in rows)
            {
                CommunitySummary? community = null;
                if (row.CommunityId is { } id && (summaries is null || !summaries.TryGetValue(id, out community)))
                {
                    continue;
                }

                if (items.Count == pageSize)
                {
                    return new(items, HasMore: true);
                }

                items.Add(new(row.Id, row.Preview, row.PublishedAt, community));
            }

            if (rows.Length <= pageSize)
            {
                return new(items, HasMore: false);
            }

            // Пропуски из-за недоступных сообществ не должны обрывать страницу.
            before = new(rows[^1].PublishedAt, rows[^1].Id);
        }
    }

    // В MVP скрытый пост недоступен всем, включая автора.
    private IQueryable<Post> VisiblePosts => database.Posts.AsNoTracking().Where(row => !row.IsHidden);
}
