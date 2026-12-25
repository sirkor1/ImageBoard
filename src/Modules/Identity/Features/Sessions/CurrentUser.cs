using System.Security.Claims;
using ImageBoard.Modules.Identity.Contracts;
using Microsoft.AspNetCore.Http;

namespace ImageBoard.Modules.Identity.Features.Sessions;

internal sealed class CurrentUser(IHttpContextAccessor accessor) : ICurrentUser
{
    public Guid? UserId => accessor.HttpContext?.User is { Identity.IsAuthenticated: true } user
        && Guid.TryParse(user.FindFirstValue(ClaimTypes.NameIdentifier), out var userId)
        ? userId
        : null;
}
