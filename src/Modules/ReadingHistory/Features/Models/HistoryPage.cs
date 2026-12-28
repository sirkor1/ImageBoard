using ImageBoard.Modules.Posts.Contracts;

namespace ImageBoard.Modules.ReadingHistory.Features;

public sealed record HistoryPage(IReadOnlyList<PostPreview> Items, string? NextCursor);
