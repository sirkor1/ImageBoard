namespace ImageBoard.Modules.Posts.Features;

public sealed record CreatePostInput(string Text, Guid? CommunityId, string?[]? Tags);
