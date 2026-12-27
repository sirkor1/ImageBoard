using ImageBoard.Modules.Voting.Contracts;
using ImageBoard.Modules.Voting.Persistence;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;

namespace ImageBoard.Modules.Voting.Features;

internal sealed class PostScores(VotingDbContext database, OperationObserver observer) : IPostScores
{
    public async Task<IReadOnlyDictionary<Guid, long>> ReadAsync(Guid[] ids, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(VoteOperation.PostScores.TelemetryName());
        var scores = await database.Scores
            .Where(row => row.Kind == "post" && ids.Contains(row.TargetId))
            .Select(row => new { row.TargetId, row.Score })
            .ToDictionaryAsync(row => row.TargetId, row => row.Score, cancellationToken);
        operation.Success();
        return scores;
    }
}
