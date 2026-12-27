using ImageBoard.Modules.Posts.Contracts;

namespace ImageBoard.Modules.Feed.Features;

internal sealed record TagCursor(string Key, PublicationBoundary Boundary);
