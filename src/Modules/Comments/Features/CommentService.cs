using ImageBoard.Modules.Comments.Contracts;
using ImageBoard.Modules.Comments.Domain;
using ImageBoard.Modules.Comments.Persistence;
using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Modules.Users.Contracts;
using ImageBoard.Observability;
using Microsoft.AspNetCore.DataProtection;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Logging;
using Npgsql;

namespace ImageBoard.Modules.Comments.Features;

internal sealed partial class CommentService(
    CommentsDbContext database,
    IPublicPosts posts,
    IPublicProfiles profiles,
    TimeProvider clock,
    IDataProtectionProvider protection,
    OperationObserver observer,
    ILogger<CommentService> logger) : ICommentService, ICommentModeration, IPublicComments
{
    private readonly IDataProtector protector = protection.CreateProtector("ImageBoard.Comments.Page.v1");

    public async Task<CreateCommentResult> CreateAsync(Guid postId, Guid authorId, Guid? expectedUserId,
        CreateCommentInput input, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommentOperation.Create.TelemetryName());
        if (expectedUserId.HasValue && expectedUserId != authorId)
        {
            return Reject(CommentRejection.AccountChanged);
        }

        if (!await posts.CanReadAsync(postId, cancellationToken))
        {
            return Reject(CommentRejection.PostUnavailable);
        }

        short depth = 0;
        if (input.ParentId is { } parentId)
        {
            var parentDepth = await database.Comments.Where(row => row.PostId == postId && row.Id == parentId)
                .Select(row => (short?)row.Depth).SingleOrDefaultAsync(cancellationToken);
            if (parentDepth is null) return Reject(CommentRejection.ParentNotFound);
            if (parentDepth >= CommentLimits.MaxDepth) return Reject(CommentRejection.DepthLimit);
            depth = (short)(parentDepth.Value + 1);
        }

        // Сбой чтения профиля не должен превращать уже зафиксированную запись в ошибку отправки.
        var authors = await profiles.GetDisplayNamesAsync([authorId], cancellationToken);
        var now = clock.GetUtcNow();
        var comment = new Comment
        {
            Id = Guid.CreateVersion7(now),
            Depth = depth,
            Status = CommentStatus.Active,
            PostId = postId,
            ParentId = input.ParentId,
            AuthorId = authorId,
            Text = input.Text.Trim(),
            // Сохраняем ту же точность до микросекунд, с которой PostgreSQL вернёт время в GET.
            CreatedAt = now.AddTicks(-(now.Ticks % TimeSpan.TicksPerMicrosecond))
        };
        database.Comments.Add(comment);
        try
        {
            await using var transaction = await database.Database.BeginTransactionAsync(cancellationToken);
            await database.SaveChangesAsync(cancellationToken);
            await database.Database.ExecuteSqlInterpolatedAsync($"""
                INSERT INTO comments.pending_views AS v (user_id, post_id, viewed_at)
                VALUES ({authorId}, {postId}, {comment.CreatedAt})
                ON CONFLICT (user_id, post_id) DO UPDATE SET viewed_at = greatest(v.viewed_at, EXCLUDED.viewed_at)
                """, cancellationToken);
            await transaction.CommitAsync(cancellationToken);
        }
        catch (DbUpdateException error) when (error.InnerException is PostgresException
            { SqlState: PostgresErrorCodes.ForeignKeyViolation, ConstraintName: "fk_comments_parent" })
        {
            // Родитель мог исчезнуть после проверки.
            return Reject(CommentRejection.ParentNotFound);
        }

        operation.Success();
        TelemetryGuard.Write(logger, static log => log.CommentCreated());
        return new(ToDetails(comment, authors, false), null);

        CreateCommentResult Reject(CommentRejection rejection)
        {
            var reason = rejection.TelemetryName();
            operation.Rejected(reason);
            TelemetryGuard.Write((logger, reason), static entry => entry.logger.CommentRejected(entry.reason));
            return new(null, rejection);
        }
    }

    public async Task<Guid?> GetActivePostIdAsync(Guid commentId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommentOperation.ActivePost.TelemetryName());
        var postId = await database.Comments
            .Where(row => row.Id == commentId && row.Status == CommentStatus.Active)
            .Select(row => (Guid?)row.PostId).SingleOrDefaultAsync(cancellationToken);
        if (postId is null || !await posts.CanReadAsync(postId.Value, cancellationToken))
        {
            operation.Rejected(CommentRejection.NotFound.TelemetryName());
            return null;
        }

        operation.Success();
        return postId;
    }

    public async Task<IReadOnlyDictionary<Guid, Guid>> ActivePostIdsAsync(Guid[] ids, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommentOperation.FilterActive.TelemetryName());
        var rows = await database.Comments.Where(row => ids.Contains(row.Id) && row.Status == CommentStatus.Active)
            .Select(row => new { row.Id, row.PostId }).ToArrayAsync(cancellationToken);
        var visible = await posts.FilterReadableAsync(rows.Select(row => row.PostId).Distinct().ToArray(), cancellationToken);
        var result = rows.Where(row => visible.Contains(row.PostId)).ToDictionary(row => row.Id, row => row.PostId);
        operation.Success();
        return result;
    }

    public async Task<CommentDetails?> GetAsync(Guid postId, Guid commentId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommentOperation.Get.TelemetryName());
        if (!await posts.CanReadAsync(postId, cancellationToken))
        {
            operation.Rejected(CommentRejection.PostUnavailable.TelemetryName());
            return null;
        }

        var row = await WithReplies(database.Comments.Where(item => item.PostId == postId && item.Id == commentId))
            .SingleOrDefaultAsync(cancellationToken);
        if (row is null)
        {
            operation.Rejected(CommentRejection.NotFound.TelemetryName());
            return null;
        }

        var authors = await profiles.GetDisplayNamesAsync([row.Entry.AuthorId], cancellationToken);
        var item = ToDetails(row.Entry, authors, row.HasReplies);
        operation.Success();
        return item;
    }

    public async Task<CommentDetails[]?> ListAsync(Guid postId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommentOperation.List.TelemetryName());
        if (!await posts.CanReadAsync(postId, cancellationToken))
        {
            operation.Rejected(CommentRejection.PostUnavailable.TelemetryName());
            return null;
        }

        var rows = await WithReplies(database.Comments.Where(row => row.PostId == postId)
            .OrderBy(row => row.CreatedAt).ThenBy(row => row.Id)).ToListAsync(cancellationToken);
        var items = await DescribeAsync(rows, cancellationToken);
        operation.Success();
        return items;
    }

    private sealed record DiscussionRow(Comment Entry, bool HasReplies);

    private IQueryable<DiscussionRow> WithReplies(IQueryable<Comment> query) =>
        query.AsNoTracking().Select(row => new DiscussionRow(row,
            // Первый ключ начиная с row.Id на индексе (post_id, parent_id, ...).
            // Даже когда почти все дети относятся к одному родителю, не сканируем их для каждого листа.
            database.Comments.Where(child => child.PostId == row.PostId &&
                    child.ParentId.HasValue && child.ParentId.Value.CompareTo(row.Id) >= 0)
                .OrderBy(child => child.ParentId).Select(child => child.ParentId == row.Id).FirstOrDefault()));

    private async Task<CommentDetails[]> DescribeAsync(List<DiscussionRow> rows, CancellationToken cancellationToken)
    {
        if (rows.Count == 0) return [];
        var authors = await profiles.GetDisplayNamesAsync(
            rows.Select(row => row.Entry.AuthorId).Distinct().ToArray(), cancellationToken);
        return rows.Select(row => ToDetails(row.Entry, authors, row.HasReplies)).ToArray();
    }

    private static CommentDetails ToDetails(Comment row, IReadOnlyDictionary<Guid, string> authors, bool hasReplies) =>
        new(row.Id, row.ParentId, row.Text, row.CreatedAt,
            new(row.AuthorId, authors.GetValueOrDefault(row.AuthorId) ?? "Автор недоступен"),
            row.LegacyDepth ?? row.Depth, row.Status.ToString(), hasReplies, row.Depth < CommentLimits.MaxDepth);
}
