using ImageBoard.Modules.Posts.Contracts;

namespace ImageBoard.Modules.Posts.Features;

/// <summary>Начало публикации и ссылки на пост и его сообщество в профиле автора.</summary>
public sealed record AuthorPost(Guid Id, string Preview, DateTimeOffset PublishedAt, PostCommunity? Community, string[] Tags);
