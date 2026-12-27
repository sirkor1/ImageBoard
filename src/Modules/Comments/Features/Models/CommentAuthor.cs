namespace ImageBoard.Modules.Comments.Features;

/// <summary>Публичные данные автора комментария.</summary>
public sealed record CommentAuthor(Guid UserId, string DisplayName);
