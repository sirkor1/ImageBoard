using ImageBoard.Modules.Comments.Domain;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Comments.Features;

internal sealed partial class CommentService
{
    public Task<CommentRejection?> DeleteAsync(Guid postId, Guid commentId, Guid authorId, Guid expectedUserId,
        CancellationToken cancellationToken) =>
        ReplaceAsync(postId, commentId, authorId, expectedUserId, cancellationToken);

    public async Task<bool> DeleteByModeratorAsync(Guid postId, Guid commentId, CancellationToken cancellationToken) =>
        await ReplaceAsync(postId, commentId, null, null, cancellationToken) is null;

    private async Task<CommentRejection?> ReplaceAsync(Guid postId, Guid commentId, Guid? authorId, Guid? expectedUserId,
        CancellationToken cancellationToken)
    {
        var moderated = authorId is null;
        var action = moderated ? CommentOperation.Moderate : CommentOperation.Delete;
        using var operation = observer.Start(action.TelemetryName());
        if (authorId != expectedUserId) return Reject(CommentRejection.AccountChanged);
        // Решение по реплике действует и при скрытом посте. Права модератора проверены до вызова контракта.
        if (!moderated && !await posts.CanReadAsync(postId, cancellationToken)) return Reject(CommentRejection.PostUnavailable);

        var target = database.Comments.Where(row => row.PostId == postId && row.Id == commentId);
        if (authorId is { } owner) target = target.Where(row => row.AuthorId == owner);
        var status = moderated ? CommentStatus.DeletedByModerator : CommentStatus.DeletedByAuthor;
        var text = moderated ? "Комментарий удалён модератором" : "Комментарий удалён пользователем";
        // Первое решение сохраняет причину. Повтор не переписывает заглушку и не создаёт второе событие.
        var changed = await target.Where(row => row.Status == CommentStatus.Active)
            .ExecuteUpdateAsync(setters => setters.SetProperty(row => row.Text, text)
                .SetProperty(row => row.Status, status), cancellationToken);
        if (changed == 0 && !await target.AnyAsync(cancellationToken)) return Reject(CommentRejection.NotFound);

        operation.Success();
        if (changed != 0)
            TelemetryGuard.Write((logger, moderated), static e => e.logger.CommentDeleted(e.moderated ? "moderator" : "author"));
        return null;

        CommentRejection Reject(CommentRejection rejection)
        {
            var reason = rejection.TelemetryName();
            operation.Rejected(reason);
            TelemetryGuard.Write((logger, reason), static entry => entry.logger.CommentRejected(entry.reason));
            return rejection;
        }
    }
}
