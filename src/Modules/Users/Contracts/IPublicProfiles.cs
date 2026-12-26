namespace ImageBoard.Modules.Users.Contracts;

/// <summary>Чтение публичного представления пользователя, в том числе для представления автора.</summary>
public interface IPublicProfiles
{
    Task<PublicProfile?> GetAsync(Guid userId, CancellationToken cancellationToken);
    Task<IReadOnlyDictionary<Guid, string>> GetDisplayNamesAsync(Guid[] userIds, CancellationToken cancellationToken);
}

/// <summary>Публичные поля профиля пользователя.</summary>
public sealed record PublicProfile(Guid UserId, string Username, string DisplayName, string? Bio);
