using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

namespace ImageBoard.Modules.Identity.Features.RegisterAccount;

[ApiController]
[AllowAnonymous]
[Route("api/identity/accounts")]
public sealed class AccountsController(AccountRegistration registration) : ControllerBase
{
    [HttpPost(Name = "RegisterAccount")]
    [EndpointSummary("Зарегистрировать учётную запись")]
    [Consumes("application/json", "application/*+json")]
    [ProducesResponseType<RegisterAccountResponse>(StatusCodes.Status201Created)]
    [ProducesResponseType<ValidationProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status409Conflict)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status415UnsupportedMediaType)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status503ServiceUnavailable)]
    public async Task<ActionResult<RegisterAccountResponse>> RegisterAsync(
        [FromBody] RegisterAccountRequest request,
        CancellationToken cancellationToken)
    {
        var username = request.Username;
        var password = request.Password;
        if (!AccountCredentials.IsValidUsername(username))
        {
            ModelState.AddModelError("username", "Используйте от 3 до 32 латинских букв, цифр или знаков подчёркивания.");
        }

        if (!AccountCredentials.IsValidPassword(password))
        {
            ModelState.AddModelError("password", "Введите от 15 до 128 символов, включая хотя бы один непробельный.");
        }

        if (!ModelState.IsValid)
        {
            return ValidationProblem(title: "Проверьте данные регистрации.");
        }

        var result = await registration.RegisterAsync(username!, password!, cancellationToken);
        return result.Status switch
        {
            AccountRegistrationStatus.Created => Created((string?)null, new RegisterAccountResponse(result.UserId)),
            AccountRegistrationStatus.UsernameTaken => Problem(statusCode: StatusCodes.Status409Conflict,
                title: "Это имя пользователя уже занято."),
            AccountRegistrationStatus.DatabaseUnavailable => Problem(statusCode: StatusCodes.Status503ServiceUnavailable,
                title: "Регистрация временно недоступна."),
            _ => throw new InvalidOperationException("Неизвестный результат регистрации.")
        };
    }
}

/// <summary>Данные для создания учётной записи.</summary>
public sealed record RegisterAccountRequest(string? Username, string? Password);

/// <summary>Идентификатор созданной учётной записи.</summary>
public sealed record RegisterAccountResponse(Guid UserId);
