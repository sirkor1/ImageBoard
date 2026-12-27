namespace ImageBoard.Modules.Comments.Features;

public sealed record CommentPage(CommentDetails[] Items, string? NextCursor);
