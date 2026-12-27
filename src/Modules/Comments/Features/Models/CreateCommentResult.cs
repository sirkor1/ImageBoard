namespace ImageBoard.Modules.Comments.Features;

public sealed record CreateCommentResult(CommentDetails? Item, CommentRejection? Rejection);
