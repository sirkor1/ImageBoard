namespace ImageBoard.Modules.Posts.Contracts;

public sealed record CommunityPostsPage(IReadOnlyList<PostPreview> Items, bool HasMore);
