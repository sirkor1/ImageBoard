namespace ImageBoard.Modules.Identity.Features.RegisterAccount;

/// <summary>Данные для создания учётной записи.</summary>
public sealed record RegisterAccountRequest(string? Username, string? Password);
