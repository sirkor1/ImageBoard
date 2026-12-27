using System.Text.Json.Serialization;
using ImageBoard.Modules.Posts.Contracts;

namespace ImageBoard.Modules.Feed.Features;

/// <summary>Публикации в порядке выбранной ленты. На последней странице курсор отсутствует.</summary>
public sealed record FeedPage(IReadOnlyList<PostPreview> Items, string? NextCursor,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] string? Tag = null);
