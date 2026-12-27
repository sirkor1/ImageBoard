namespace ImageBoard.Modules.Posts.Contracts;

/// <summary>Принадлежность нужна и после скрытия, чтобы проверить право чтения журнала.</summary>
public interface IPostModeration
{
    Task<IReadOnlySet<Guid>> FilterByCommunitiesAsync(Guid[] postIds, Guid[] communityIds, CancellationToken cancellationToken);
    Task HideAsync(Guid postId, CancellationToken cancellationToken);
}
