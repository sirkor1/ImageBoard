namespace ImageBoard.Modules.Identity.Features.Sessions;

/// <summary>Имя и пароль существующей учётной записи.</summary>
public sealed record StartSessionRequest(string? Username, string? Password);
