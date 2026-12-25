namespace ImageBoard.Modules.Identity.Contracts;

/// <summary>Идентификатор пользователя, аутентифицированного для текущего запроса.</summary>
public interface ICurrentUser
{
    Guid? UserId { get; }
}
