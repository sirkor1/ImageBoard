namespace ImageBoard.Modules.ReadingHistory.Contracts;

public interface ISeenPosts
{
    Task<IReadOnlySet<Guid>> FilterAsync(Guid userId, Guid[] candidates, CancellationToken cancellationToken);
}
