namespace ImageBoard.Modules.Voting.Features;

public interface IVoteQueue
{
    VoteRejection? Enqueue(string kind, Guid id, Guid userId, Guid? expectedUserId, short value);
}
