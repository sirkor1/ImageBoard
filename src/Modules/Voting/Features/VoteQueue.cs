using System.Threading.Channels;
using ImageBoard.Modules.Voting.Domain;
using ImageBoard.Observability;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Voting.Features;

internal sealed class VoteQueue(Channel<VoteInput> channel, OperationObserver observer, ILogger<VoteQueue> logger) : IVoteQueue
{
    public VoteRejection? Enqueue(string kind, Guid id, Guid userId, Guid? expectedUserId, short value)
    {
        using var operation = observer.Start(VoteOperation.Enqueue.TelemetryName());
        if (expectedUserId.HasValue && expectedUserId != userId) return Reject(VoteRejection.AccountChanged);

        // TryWrite при FullMode.Wait сразу сообщает об отказе и не вытесняет принятый голос.
        if (!channel.Writer.TryWrite(new VoteInput(kind, id, userId, value))) return Reject(VoteRejection.QueueFull);
        operation.Success();
        return null;

        VoteRejection Reject(VoteRejection rejection)
        {
            var reason = rejection.TelemetryName();
            operation.Rejected(reason);
            TelemetryGuard.Write((logger, reason), static entry => entry.logger.VoteRejected(entry.reason));
            return rejection;
        }
    }
}
