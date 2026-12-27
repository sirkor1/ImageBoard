namespace ImageBoard.Modules.Comments.Features;

/// <summary>Реплика в обсуждении и ссылка на исходный комментарий для ответа.</summary>
public sealed record CommentDetails(Guid Id, Guid? ParentId, string Text, DateTimeOffset CreatedAt, CommentAuthor Author,
    short Depth, string Status, bool HasReplies, bool CanReply);
