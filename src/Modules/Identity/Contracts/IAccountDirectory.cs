namespace ImageBoard.Modules.Identity.Contracts;

/// <summary>Чтение публичного имени зарегистрированной учётной записи по её идентификатору.</summary>
public interface IAccountDirectory
{
    Task<string?> GetUsernameAsync(Guid userId, CancellationToken cancellationToken);
    Task<IReadOnlyDictionary<Guid, string>> GetUsernamesAsync(Guid[] userIds, CancellationToken cancellationToken);
}
