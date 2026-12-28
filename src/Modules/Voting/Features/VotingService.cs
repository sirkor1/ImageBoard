using ImageBoard.Modules.Comments.Contracts;
using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Modules.Voting.Domain;
using ImageBoard.Modules.Voting.Persistence;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Voting.Features;

internal sealed class VotingService(
    VotingDbContext database,
    IPublicPosts posts,
    IPublicComments comments,
    TimeProvider clock,
    OperationObserver observer,
    ILogger<VotingService> logger) : IVotingService
{
    internal async Task<int> ApplyAsync(IReadOnlyCollection<VoteInput> votes, CancellationToken cancellationToken)
    {
        var allowed = new List<(VoteInput Vote, Guid PostId)>(votes.Count);
        foreach (var group in votes.GroupBy(vote => vote.Kind))
        {
            var ids = group.Select(vote => vote.Id).Distinct().ToArray();
            var visible = await VisibleAsync(group.Key, ids, cancellationToken);
            foreach (var vote in group)
            {
                if (visible.TryGetValue(vote.Id, out var postId))
                    allowed.Add((vote, postId));
                else
                    TelemetryGuard.Write(logger, static log => log.VoteRejected(VoteRejection.NotFound.TelemetryName()));
            }
        }

        if (allowed.Count > 0)
        {
            var changed = await database.ApplyAsync(allowed, clock.GetUtcNow(), cancellationToken);
            if (changed > 0)
                TelemetryGuard.Write((logger, changed), static entry => entry.logger.VoteChanged(entry.changed));
        }
        return votes.Count - allowed.Count;
    }

    public async Task<VoteSummary[]> ReadAsync(string kind, Guid[] ids, Guid? userId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(VoteOperation.Summary.TelemetryName());
        var visible = await VisibleAsync(kind, ids, cancellationToken);
        var targets = ids.Distinct().Where(visible.ContainsKey).ToArray();
        // Сумма и личный выбор читаются в одном снимке PostgreSQL.
        var scores = await database.Scores.Where(row => row.Kind == kind && targets.Contains(row.TargetId))
            .Select(row => new VoteSummary(row.TargetId, row.Score, database.Votes
                .Where(vote => vote.Kind == row.Kind && vote.TargetId == row.TargetId && vote.UserId == userId)
                .Select(vote => vote.Value).FirstOrDefault()))
            .ToDictionaryAsync(row => row.Id, cancellationToken);
        var result = targets.Select(id => scores.GetValueOrDefault(id) ?? new VoteSummary(id, 0, 0)).ToArray();
        operation.Success();
        return result;
    }

    private async Task<IReadOnlyDictionary<Guid, Guid>> VisibleAsync(string kind, Guid[] ids, CancellationToken cancellationToken) =>
        kind switch
        {
            "post" => (await posts.FilterReadableAsync(ids, cancellationToken)).ToDictionary(id => id),
            "comment" => await comments.ActivePostIdsAsync(ids, cancellationToken),
            _ => throw new ArgumentOutOfRangeException(nameof(kind))
        };
}
