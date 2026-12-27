namespace ImageBoard.Modules.Voting.Persistence;

internal sealed class Vote
{
    public required string Kind { get; init; }
    public required Guid TargetId { get; init; }
    public required Guid UserId { get; init; }
    public required short Value { get; set; }
}
