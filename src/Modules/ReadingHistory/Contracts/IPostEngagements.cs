namespace ImageBoard.Modules.ReadingHistory.Contracts;

/// <summary>Владелец действия выдаёт только подтверждённые отметки и удаляет лишь перенесённые версии.</summary>
public interface IPostEngagements
{
    Task<PostEngagement[]> ReadAsync(Guid userId, int limit, CancellationToken cancellationToken);
    Task<Guid[]> FilterAsync(Guid userId, Guid[] candidates, CancellationToken cancellationToken);
    Task AcknowledgeAsync(Guid userId, PostEngagement[] batch, CancellationToken cancellationToken);
}
