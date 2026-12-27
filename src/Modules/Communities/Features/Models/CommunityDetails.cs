namespace ImageBoard.Modules.Communities.Features;

/// <summary>Данные сообщества, доступные любому посетителю.</summary>
public sealed record CommunityDetails(Guid Id, string Name, string Rules);
