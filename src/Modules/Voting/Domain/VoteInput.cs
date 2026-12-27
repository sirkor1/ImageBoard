namespace ImageBoard.Modules.Voting.Domain;

internal sealed record VoteInput(string Kind, Guid Id, Guid UserId, short Value);
