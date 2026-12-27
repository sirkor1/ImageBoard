namespace ImageBoard.Modules.Voting.Persistence;

internal sealed class VoteScore
{
    public required string Kind { get; init; }
    public required Guid TargetId { get; init; }
    public long Score { get; set; }
}
