namespace ImageBoard.Modules.Comments.Contracts;

public interface IPublicComments
{
    /// <summary>Пост для ссылки на активную реплику. Возвращает null при отказе в чтении.</summary>
    Task<Guid?> GetActivePostIdAsync(Guid commentId, CancellationToken cancellationToken);

    /// <summary>Активные комментарии с доступным постом. Статус родителя не влияет на ответ.</summary>
    Task<IReadOnlySet<Guid>> FilterActiveAsync(Guid[] ids, CancellationToken cancellationToken);
}
