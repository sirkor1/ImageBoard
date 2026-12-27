namespace ImageBoard.Modules.Posts.Features;

/// <summary>Порция доступных постов одного автора, начиная с самых новых.</summary>
public sealed record AuthorPostsPage(IReadOnlyList<AuthorPost> Items, bool HasMore);
