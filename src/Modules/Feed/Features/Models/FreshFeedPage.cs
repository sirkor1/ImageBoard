using ImageBoard.Modules.Posts.Contracts;

namespace ImageBoard.Modules.Feed.Features;

/// <summary>Публикации от новых к старым. На последней странице курсор отсутствует.</summary>
public sealed record FreshFeedPage(IReadOnlyList<PostPreview> Items, string? NextCursor);
