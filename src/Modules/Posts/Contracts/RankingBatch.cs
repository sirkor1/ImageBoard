namespace ImageBoard.Modules.Posts.Contracts;

public sealed record RankingBatch(string Snapshot, IReadOnlyList<RankingCandidate> Items);
