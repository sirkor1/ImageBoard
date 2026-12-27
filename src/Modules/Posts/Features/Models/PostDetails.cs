using ImageBoard.Modules.Communities.Contracts;
using ImageBoard.Modules.Posts.Contracts;

namespace ImageBoard.Modules.Posts.Features;

/// <summary>Публикация, доступная читателю по прямой ссылке.</summary>
public sealed record PostDetails(
    Guid Id, string Text, DateTimeOffset PublishedAt, PostAuthor Author, CommunitySummary? Community, string[] Tags);
