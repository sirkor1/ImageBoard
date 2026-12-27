namespace ImageBoard.Modules.Voting.Contracts;

/// <summary>Суммы голосов для ранжирования. Отсутствие записи означает ноль. Доступ проверяет Posts при выдаче.</summary>
public interface IPostScores
{
    Task<IReadOnlyDictionary<Guid, long>> ReadAsync(Guid[] ids, CancellationToken cancellationToken);
}
