namespace ImageBoard.Modules.Communities.Features;

internal sealed record CreateCommunityResult(Guid? Id, CommunityRejection? Rejection);
