namespace ImageBoard.Modules.Posts.Features;

public sealed record CreatePostResult(Guid? Id, PostRejection? Rejection);
