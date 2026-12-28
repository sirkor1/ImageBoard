namespace ImageBoard.Modules.Comments.Contracts;

public interface IPublicComments
{
    /// <summary>Пост для ссылки на активную реплику. Возвращает null при отказе в чтении.</summary>
    Task<Guid?> GetActivePostIdAsync(Guid commentId, CancellationToken cancellationToken);

    /// <summary>Активные комментарии с доступным постом. Статус родителя не влияет на ответ.</summary>
    Task<IReadOnlyDictionary<Guid, Guid>> ActivePostIdsAsync(Guid[] ids, CancellationToken cancellationToken);
}
