namespace ImageBoard.Modules.Identity.Features.Sessions;

/// <summary>Идентификатор и имя пользователя текущей сессии.</summary>
public sealed record SessionResponse(Guid UserId, string Username);
