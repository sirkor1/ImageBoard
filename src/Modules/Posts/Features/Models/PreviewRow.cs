namespace ImageBoard.Modules.Posts.Features;

internal sealed record PreviewRow(
    Guid Id, Guid AuthorId, DateTimeOffset PublishedAt, Guid? CommunityId, string Preview, string[] Tags);
