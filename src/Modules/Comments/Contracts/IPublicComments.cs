namespace ImageBoard.Modules.Comments.Contracts;

public interface IPublicComments
{
    /// <summary>Активные комментарии с доступным постом. Статус родителя не влияет на ответ.</summary>
    Task<IReadOnlySet<Guid>> FilterActiveAsync(Guid[] ids, CancellationToken cancellationToken);
}
