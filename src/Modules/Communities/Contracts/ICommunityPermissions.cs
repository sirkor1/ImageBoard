namespace ImageBoard.Modules.Communities.Contracts;

/// <summary>Проверка прав пользователя в конкретном сообществе.</summary>
public interface ICommunityPermissions
{
    /// <summary>Разрешает публикацию только действующему участнику или владельцу.</summary>
    Task<bool> CanPublishAsync(Guid communityId, Guid userId, CancellationToken cancellationToken);
}
