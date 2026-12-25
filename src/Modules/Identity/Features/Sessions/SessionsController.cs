using System.Globalization;
using System.Security.Claims;
using ImageBoard.Modules.Identity.Contracts;
using Microsoft.AspNetCore.Authentication;
using Microsoft.AspNetCore.Authentication.Cookies;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

namespace ImageBoard.Modules.Identity.Features.Sessions;

[ApiController]
[Authorize]
[Route("api/identity/session")]
[ResponseCache(Location = ResponseCacheLocation.None, NoStore = true)]
public sealed class SessionsController(IAccountSessions sessions, ICurrentUser currentUser) : ControllerBase
{
    [HttpPost(Name = "StartSession")]
    [AllowAnonymous]
    [EndpointSummary("Войти в учётную запись")]
    [Consumes("application/json", "application/*+json")]
    [ProducesResponseType<SessionResponse>(StatusCodes.Status200OK)]
    [ProducesResponseType<ValidationProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status401Unauthorized)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status415UnsupportedMediaType)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status429TooManyRequests)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status503ServiceUnavailable)]
    public async Task<ActionResult<SessionResponse>> StartAsync([FromBody] StartSessionRequest request,
        CancellationToken cancellationToken)
    {
        if (!sessions.IsConfigured)
        {
            return Problem(statusCode: StatusCodes.Status503ServiceUnavailable, title: "Вход временно недоступен.");
        }

        var result = await sessions.StartAsync(request.Username, request.Password, cancellationToken);
        if (result.RetryAfter is { } retryAfter)
        {
            var seconds = Math.Max(1, (int)Math.Ceiling(retryAfter.TotalSeconds));
            Response.Headers.RetryAfter = seconds.ToString(CultureInfo.InvariantCulture);
            return Problem(statusCode: StatusCodes.Status429TooManyRequests, title: "Слишком много попыток входа.");
        }

        if (result.Session is not { } session)
        {
            return Problem(statusCode: StatusCodes.Status401Unauthorized, title: "Неверное имя пользователя или пароль.");
        }

        var scheme = CookieAuthenticationDefaults.AuthenticationScheme;
        Claim[] claims =
        [
            new(ClaimTypes.NameIdentifier, session.UserId.ToString()),
            new(ClaimTypes.Name, session.Username),
            new(SessionCookieEvents.SessionIdClaim, session.Id.ToString())
        ];
        await HttpContext.SignInAsync(scheme, new ClaimsPrincipal(new ClaimsIdentity(claims, scheme)),
            new AuthenticationProperties { ExpiresUtc = session.ExpiresAt });
        return Ok(new SessionResponse(session.UserId, session.Username));
    }

    [HttpGet(Name = "GetCurrentSession")]
    [EndpointSummary("Получить текущего пользователя")]
    [ProducesResponseType<SessionResponse>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status401Unauthorized)]
    public ActionResult<SessionResponse> GetCurrent() =>
        currentUser.UserId is { } userId && User.Identity?.Name is { } username
            ? Ok(new SessionResponse(userId, username))
            : Unauthorized();

    [HttpDelete(Name = "EndSession")]
    [EndpointSummary("Завершить текущую сессию")]
    [ProducesResponseType(StatusCodes.Status204NoContent)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status401Unauthorized)]
    public async Task<IActionResult> EndAsync(CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } userId
            || !Guid.TryParse(User.FindFirstValue(SessionCookieEvents.SessionIdClaim), out var sessionId))
        {
            return Unauthorized();
        }

        await sessions.EndAsync(sessionId, userId, cancellationToken);
        await HttpContext.SignOutAsync(CookieAuthenticationDefaults.AuthenticationScheme);
        return NoContent();
    }
}

/// <summary>Имя и пароль существующей учётной записи.</summary>
public sealed record StartSessionRequest(string? Username, string? Password);

/// <summary>Идентификатор и имя пользователя текущей сессии.</summary>
public sealed record SessionResponse(Guid UserId, string Username);
