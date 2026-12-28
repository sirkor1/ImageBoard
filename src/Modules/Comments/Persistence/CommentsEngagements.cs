using ImageBoard.Modules.ReadingHistory.Contracts;
using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Comments.Persistence;

internal sealed class CommentsEngagements(CommentsDbContext database) : IPostEngagements
{
    public Task<PostEngagement[]> ReadAsync(Guid userId, int limit, CancellationToken cancellationToken) =>
        database.Database.SqlQuery<PostEngagement>($"""
            SELECT post_id AS "PostId", viewed_at AS "ViewedAt" FROM comments.pending_views
            WHERE user_id = {userId} ORDER BY post_id LIMIT {limit}
            """).ToArrayAsync(cancellationToken);

    public Task<Guid[]> FilterAsync(Guid userId, Guid[] candidates, CancellationToken cancellationToken) =>
        database.Database.SqlQuery<Guid>($"""
            SELECT post_id AS "Value" FROM comments.pending_views
            WHERE user_id = {userId} AND post_id = ANY({candidates})
            """).ToArrayAsync(cancellationToken);

    public Task AcknowledgeAsync(Guid userId, PostEngagement[] batch, CancellationToken cancellationToken)
    {
        var ids = batch.Select(e => e.PostId).ToArray();
        var times = batch.Select(e => e.ViewedAt).ToArray();
        // Конкурентное действие с более поздним временем должно остаться для следующей выдачи.
        return database.Database.ExecuteSqlInterpolatedAsync($"""
            DELETE FROM comments.pending_views v USING unnest({ids}::uuid[], {times}::timestamptz[]) AS b(id, at)
            WHERE v.user_id = {userId} AND v.post_id = b.id AND v.viewed_at = b.at
            """, cancellationToken);
    }
}
