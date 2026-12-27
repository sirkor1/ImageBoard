namespace ImageBoard.Modules.Communities.Contracts;

/// <summary>Публичные данные сообщества для ссылок в публикациях.</summary>
public interface IPublicCommunities
{
    /// <summary>Проверяет существование публичного сообщества без загрузки данных.</summary>
    Task<bool> ExistsAsync(Guid id, CancellationToken cancellationToken);

    Task<CommunitySummary?> GetSummaryAsync(Guid id, CancellationToken cancellationToken);

    /// <summary>Возвращает только существующие публичные сообщества из переданного набора.</summary>
    Task<IReadOnlyDictionary<Guid, CommunitySummary>> GetSummariesAsync(
        Guid[] ids, CancellationToken cancellationToken);
}

/// <summary>Идентификатор и название сообщества.</summary>
public sealed record CommunitySummary(Guid Id, string Name);
