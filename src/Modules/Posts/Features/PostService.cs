using ImageBoard.Modules.Communities.Contracts;
using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Modules.Posts.Persistence;
using ImageBoard.Modules.Users.Contracts;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Posts.Features;

internal sealed class PostService(
    PostsDbContext database,
    ICommunityPermissions permissions,
    IPublicCommunities communities,
    IPublicProfiles profiles,
    TimeProvider clock,
    OperationObserver observer,
    ILogger<PostService> logger) : IPostService, IPublicPosts
{
    public async Task<CreatePostResult> CreateAsync(Guid authorId, Guid? expectedUserId, CreatePostInput input, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(PostOperation.Create.TelemetryName());
        if (expectedUserId.HasValue && expectedUserId != authorId)
        {
            var reason = PostRejection.AccountChanged.TelemetryName();
            operation.Rejected(reason);
            TelemetryGuard.Write((logger, reason), static entry => entry.logger.PostPublishingDenied(entry.reason));
            return new(null, PostRejection.AccountChanged);
        }

        if (input.CommunityId is { } communityId &&
            !await permissions.CanPublishAsync(communityId, authorId, cancellationToken))
        {
            var reason = PostRejection.PublishingDenied.TelemetryName();
            operation.Rejected(reason);
            TelemetryGuard.Write((logger, reason), static entry => entry.logger.PostPublishingDenied(entry.reason));
            return new(null, PostRejection.PublishingDenied);
        }

        var post = new Post
        {
            Id = Guid.NewGuid(),
            AuthorId = authorId,
            CommunityId = input.CommunityId,
            Text = input.Text.Trim(),
            PublishedAt = clock.GetUtcNow()
        };
        database.Posts.Add(post);
        await database.SaveChangesAsync(cancellationToken);

        operation.Success();
        TelemetryGuard.Write(logger, static log => log.PostPublished());
        return new(post.Id, null);
    }

    public async Task<bool> CanReadAsync(Guid id, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(PostOperation.CanRead.TelemetryName());
        var post = await VisiblePosts.Where(row => row.Id == id)
            .Select(row => new { row.AuthorId, row.CommunityId }).SingleOrDefaultAsync(cancellationToken);
        if (post is null ||
            (post.CommunityId is { } communityId && !await communities.ExistsAsync(communityId, cancellationToken)) ||
            !await profiles.ExistsAsync(post.AuthorId, cancellationToken))
        {
            operation.Rejected(PostRejection.NotFound.TelemetryName());
            return false;
        }

        operation.Success();
        return true;
    }

    public async Task<IReadOnlySet<Guid>> FilterReadableAsync(Guid[] ids, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(PostOperation.FilterReadable.TelemetryName());
        var rows = await VisiblePosts.Where(row => ids.Contains(row.Id))
            .Select(row => new { row.Id, row.AuthorId, row.CommunityId }).ToArrayAsync(cancellationToken);
        var authors = await profiles.GetDisplayNamesAsync(
            rows.Select(row => row.AuthorId).Distinct().ToArray(), cancellationToken);
        var communityIds = rows.Select(row => row.CommunityId).OfType<Guid>().Distinct().ToArray();
        var summaries = communityIds.Length == 0 ? null : await communities.GetSummariesAsync(communityIds, cancellationToken);
        var result = rows.Where(row => authors.ContainsKey(row.AuthorId) &&
                (row.CommunityId is not { } id || summaries?.ContainsKey(id) == true))
            .Select(row => row.Id).ToHashSet();
        operation.Success();
        return result;
    }

    public async Task<PostDetails?> GetAsync(Guid id, CancellationToken cancellationToken)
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
        if (await profiles.GetAsync(authorId, cancellationToken) is not { } author)
        {
            operation.Rejected(PostRejection.NotFound.TelemetryName());
            return null;
        }

        const int pageSize = 10;
        var items = await ReadPageAsync(VisiblePosts.Where(row => row.AuthorId == authorId),
            author, before, pageSize + 1, cancellationToken);
        var page = items.Take(pageSize).Select(item =>
            new AuthorPost(item.Id, item.Preview, item.PublishedAt, item.Community)).ToArray();
        operation.Success();
        return new(page, items.Count > pageSize);
    }

    public async Task<PublicPostBatch> ReadLatestAsync(
        int count, PublicationBoundary? before, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(PostOperation.Latest.TelemetryName());
        // Фиксируем только состав публикаций. Скрытие и доступность ссылок проверяем сейчас.
        var snapshot = before?.Snapshot ?? await database.Database
            .SqlQueryRaw<string>("SELECT pg_current_snapshot()::text AS \"Value\"")
            .SingleAsync(cancellationToken);
        var query = database.Posts.FromSql($"""
            SELECT * FROM posts.posts WHERE pg_visible_in_snapshot(created_xid, {snapshot}::pg_snapshot)
            """);
        var items = await ReadPageAsync(Visible(query), null,
            before is null ? null : new(before.PublishedAt, before.Id), count, cancellationToken);
        operation.Success();
        return new(snapshot, items);
    }

    private async Task<List<PostPreview>> ReadPageAsync(IQueryable<Post> query, PublicProfile? author,
        PostCursor? before, int count, CancellationToken cancellationToken)
    {
        const int scanSize = 256;
        var batchSize = Math.Min(count, scanSize);
        var items = new List<PostPreview>(batchSize);
        while (items.Count < count)
        {
            cancellationToken.ThrowIfCancellationRequested();
            var remaining = query;
            if (before is not null)
            {
                remaining = query.Where(row => EF.Functions.LessThan(
                    ValueTuple.Create(row.PublishedAt, row.Id), ValueTuple.Create(before.PublishedAt, before.Id)));
            }

            var rows = await remaining.OrderByDescending(row => row.PublishedAt).ThenByDescending(row => row.Id)
                .Take(batchSize)
                .Select(row => new { row.Id, row.AuthorId, row.PublishedAt, row.CommunityId, Preview = row.Text.Substring(0, 160) })
                .ToArrayAsync(cancellationToken);
            if (rows.Length == 0) break;

            var authors = author is null
                ? await profiles.GetDisplayNamesAsync(rows.Select(row => row.AuthorId).Distinct().ToArray(), cancellationToken)
                : null;
            var ids = rows.Select(row => row.CommunityId).OfType<Guid>().Distinct().ToArray();
            var summaries = ids.Length == 0 ? null : await communities.GetSummariesAsync(ids, cancellationToken);
            foreach (var row in rows)
            {
                CommunitySummary? community = null;
                if (row.CommunityId is { } id && (summaries is null || !summaries.TryGetValue(id, out community)))
                {
                    continue;
                }

                var name = author?.DisplayName ?? authors?.GetValueOrDefault(row.AuthorId);
                if (name is null) continue;

                items.Add(new(row.Id, row.Preview, row.PublishedAt, new(row.AuthorId, name),
                    community is null ? null : new(community.Id, community.Name)));
                if (items.Count == count) break;
            }

            if (rows.Length < batchSize) break;
            batchSize = scanSize;
            // Пропуски из-за недоступных авторов и сообществ не должны обрывать страницу.
            before = new(rows[^1].PublishedAt, rows[^1].Id);
        }

        return items;
    }

    // В MVP скрытый пост недоступен всем, включая автора.
    private IQueryable<Post> VisiblePosts => Visible(database.Posts);
    private static IQueryable<Post> Visible(IQueryable<Post> posts) => posts.AsNoTracking().Where(row => !row.IsHidden);
}
