using System.Text.Json.Serialization;

namespace ImageBoard.Modules.Posts.Contracts;

public sealed record CommunityPostsPage(IReadOnlyList<PostPreview> Items, bool HasMore,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] string? NextCursor = null);
