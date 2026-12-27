namespace ImageBoard.Modules.Voting.Features;

public sealed record VoteSummary(Guid Id, long Score, short Choice);
