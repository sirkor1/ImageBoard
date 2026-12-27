namespace ImageBoard.Modules.Voting.Features;

public sealed record VotePageResponse(Guid? ViewerId, VoteSummary[] Items);
