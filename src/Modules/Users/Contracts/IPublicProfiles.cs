namespace ImageBoard.Modules.Users.Contracts;

/// <summary>Чтение публичного представления пользователя, в том числе для представления автора.</summary>
public interface IPublicProfiles
{
    /// <summary>Проверяет существование публичного профиля по наличию учётной записи без загрузки данных.</summary>
    Task<bool> ExistsAsync(Guid id, CancellationToken cancellationToken);

    Task<PublicProfile?> GetAsync(Guid userId, CancellationToken cancellationToken);
    Task<IReadOnlyDictionary<Guid, string>> GetDisplayNamesAsync(Guid[] userIds, CancellationToken cancellationToken);
}

/// <summary>Публичные поля профиля пользователя.</summary>
public sealed record PublicProfile(Guid UserId, string Username, string DisplayName, string? Bio);
