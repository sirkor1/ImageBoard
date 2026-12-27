using ImageBoard.Modules.Posts.Contracts;

namespace ImageBoard.Modules.Posts.Features;

public sealed record CommunityPostsPage(IReadOnlyList<PostPreview> Items, bool HasMore);
