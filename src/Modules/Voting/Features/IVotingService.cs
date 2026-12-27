namespace ImageBoard.Modules.Voting.Features;

public interface IVotingService
{
    Task<VoteSummary[]> ReadAsync(string kind, Guid[] ids, Guid? userId, CancellationToken cancellationToken);
}
