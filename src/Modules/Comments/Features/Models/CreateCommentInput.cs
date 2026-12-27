namespace ImageBoard.Modules.Comments.Features;

public sealed record CreateCommentInput(string Text, Guid? ParentId);
