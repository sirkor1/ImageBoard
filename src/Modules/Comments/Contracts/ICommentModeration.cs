namespace ImageBoard.Modules.Comments.Contracts;

/// <summary>Применяет уже разрешённое решение модерации. Не принимает инициатора или причину из HTTP.</summary>
public interface ICommentModeration
{
    Task<bool> DeleteByModeratorAsync(Guid postId, Guid commentId, CancellationToken cancellationToken);
}
