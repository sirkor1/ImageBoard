using System.Security.Claims;
using Microsoft.AspNetCore.Authentication.Cookies;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;

namespace ImageBoard.Modules.Identity.Features.Sessions;

internal sealed class SessionCookieEvents(IAccountSessions sessions) : CookieAuthenticationEvents
{
    internal const string CookieName = "ImageBoard.Session";
    internal const string SessionIdClaim = "imageboard_session_id";

    public override async Task ValidatePrincipal(CookieValidatePrincipalContext context)
    {
        // Диагностика и запросы без маршрута не зависят от состояния сессии.
        var endpoint = context.HttpContext.GetEndpoint();
        if (endpoint is null || endpoint.Metadata.GetMetadata<IAllowAnonymous>() is not null
            || !sessions.IsConfigured || context.Principal is not { Identity.Name: not null } user
            || !Guid.TryParse(user.FindFirstValue(SessionIdClaim), out var sessionId)
            || !Guid.TryParse(user.FindFirstValue(ClaimTypes.NameIdentifier), out var userId)
            || !await sessions.IsActiveAsync(sessionId, userId, context.HttpContext.RequestAborted))
        {
            context.RejectPrincipal();
        }
    }
}
