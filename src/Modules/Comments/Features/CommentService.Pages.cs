using System.Globalization;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Comments.Features;

internal sealed partial class CommentService
{
    public async Task<CommentDetails[]?> ReadContextAsync(Guid postId, Guid commentId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommentOperation.Context.TelemetryName());
        if (!await posts.CanReadAsync(postId, cancellationToken))
        {
            operation.Rejected(CommentRejection.PostUnavailable.TelemetryName());
            return null;
        }

        // Для прямой ссылки читаем только цепочку предков. Ограничение действует внутри рекурсии.
        var chain = database.Comments.FromSql($"""
            WITH RECURSIVE path AS (
                SELECT c.*, 1 AS step FROM comments.comments c
                WHERE c.post_id = {postId} AND c.id = {commentId}
                UNION ALL
                SELECT p.*, path.step + 1 FROM path
                JOIN comments.comments p ON p.post_id = path.post_id AND p.id = path.parent_id
                WHERE path.step < 50
            )
            SELECT * FROM path
            """);
        var rows = await WithReplies(chain.OrderByDescending(row => row.LegacyDepth ?? row.Depth))
            .ToListAsync(cancellationToken);
        if (rows.Count == 0)
        {
            operation.Rejected(CommentRejection.NotFound.TelemetryName());
            return null;
        }

        var items = await DescribeAsync(rows, cancellationToken);
        operation.Success();
        return items;
    }

    public async Task<CommentPageResult> ReadPageAsync(Guid postId, Guid? parentId, string? limit, string? cursor,
        CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommentOperation.Page.TelemetryName());
        var size = 20;
        if (limit is not null && (limit.Contains('\0') ||
            !int.TryParse(limit, NumberStyles.None, CultureInfo.InvariantCulture, out size) || size is < 1 or > 50))
            return Reject(CommentRejection.InvalidLimit);

        var after = cursor is null ? null : CommentCursor.Decode(protector, cursor, postId, parentId);
        if (cursor is not null && after is null) return Reject(CommentRejection.InvalidCursor);

        if (!await posts.CanReadAsync(postId, cancellationToken)) return Reject(CommentRejection.PostUnavailable);
        if (parentId is { } parent && !await database.Comments.AnyAsync(
            row => row.PostId == postId && row.Id == parent, cancellationToken))
            return Reject(CommentRejection.ParentNotFound);

        var level = database.Comments.Where(row => row.PostId == postId && row.ParentId == parentId);
        if (after is not null)
        {
            level = level.Where(row => EF.Functions.GreaterThan(
                ValueTuple.Create(row.CreatedAt, row.Id), ValueTuple.Create(after.CreatedAt, after.Id)));
        }

        var rows = await WithReplies(level.OrderBy(row => row.CreatedAt).ThenBy(row => row.Id).Take(size + 1))
            .ToListAsync(cancellationToken);
        string? next = null;
        if (rows.Count > size)
        {
            rows.RemoveAt(size);
            var last = rows[^1].Entry;
            next = new CommentCursor(postId, parentId, last.CreatedAt, last.Id).Encode(protector);
        }

        var items = await DescribeAsync(rows, cancellationToken);
        operation.Success();
        return new(new CommentPage(items, next), null);

        CommentPageResult Reject(CommentRejection rejection)
        {
            var reason = rejection.TelemetryName();
            operation.Rejected(reason);
            TelemetryGuard.Write((logger, reason), static entry => entry.logger.CommentRejected(entry.reason));
            return new(null, rejection);
        }
    }
}
