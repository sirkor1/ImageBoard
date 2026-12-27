namespace ImageBoard.Modules.Communities.Features;

/// <summary>Роль и право публикации пользователя текущей сессии.</summary>
public sealed record MembershipStatus(string Role, bool CanPublish);
