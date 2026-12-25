namespace ImageBoard.Modules.Identity.Persistence;

internal sealed class Account
{
    public required Guid Id { get; init; }
    public required string Username { get; init; }
    public required string NormalizedUsername { get; init; }
    public string PasswordHash { get; set; } = string.Empty;
}
