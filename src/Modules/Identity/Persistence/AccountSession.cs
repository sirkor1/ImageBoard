namespace ImageBoard.Modules.Identity.Persistence;

internal sealed class AccountSession
{
    public required Guid Id { get; init; }
    public required Guid AccountId { get; init; }
    public required DateTimeOffset ExpiresAt { get; init; }
}
