using System.Globalization;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Comments.Features;

internal sealed partial class CommentService
{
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
