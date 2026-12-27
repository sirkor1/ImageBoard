namespace ImageBoard.Modules.Identity.Contracts;

/// <summary>Чтение публичного имени зарегистрированной учётной записи по её идентификатору.</summary>
public interface IAccountDirectory
{
    /// <summary>Проверяет существование учётной записи без загрузки данных.</summary>
    Task<bool> ExistsAsync(Guid id, CancellationToken cancellationToken);

    Task<string?> GetUsernameAsync(Guid userId, CancellationToken cancellationToken);
    Task<IReadOnlyDictionary<Guid, string>> GetUsernamesAsync(Guid[] userIds, CancellationToken cancellationToken);
}
