namespace ImageBoard.Modules.Communities.Contracts;

/// <summary>Публичные данные сообщества для ссылок в публикациях.</summary>
public interface IPublicCommunities
{
    Task<CommunitySummary?> GetSummaryAsync(Guid id, CancellationToken cancellationToken);
}

/// <summary>Идентификатор и название сообщества.</summary>
public sealed record CommunitySummary(Guid Id, string Name);
