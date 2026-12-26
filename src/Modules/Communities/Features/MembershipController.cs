using ImageBoard.Modules.Identity.Contracts;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

namespace ImageBoard.Modules.Communities.Features;

[ApiController]
[Authorize]
[Route("api/communities/{id:guid}/membership")]
[ResponseCache(Location = ResponseCacheLocation.None, NoStore = true)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status401Unauthorized)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status404NotFound)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status500InternalServerError)]
public sealed class MembershipController(MembershipService memberships, ICurrentUser currentUser) : ControllerBase
{
    [HttpGet(Name = "GetMyCommunityMembership")]
    [EndpointSummary("Прочитать свою роль и право публикации")]
    [ProducesResponseType<MembershipResponse>(StatusCodes.Status200OK)]
    public async Task<ActionResult<MembershipResponse>> GetAsync(Guid id, CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } userId)
        {
            return Unauthorized();
        }

        var membership = await memberships.GetAsync(id, userId, cancellationToken);
        return membership is null ? NotFound() : Ok(membership);
    }

    [HttpPut(Name = "JoinCommunity")]
    [EndpointSummary("Вступить в сообщество")]
    [ProducesResponseType(StatusCodes.Status204NoContent)]
    public async Task<IActionResult> JoinAsync(Guid id, CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } userId)
        {
            return Unauthorized();
        }

        return await memberships.JoinAsync(id, userId, cancellationToken) ? NoContent() : NotFound();
    }

    [HttpDelete(Name = "LeaveCommunity")]
    [EndpointSummary("Выйти из сообщества")]
    [ProducesResponseType(StatusCodes.Status204NoContent)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status409Conflict)]
    public async Task<IActionResult> LeaveAsync(Guid id, CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } userId)
        {
            return Unauthorized();
        }

        return await memberships.LeaveAsync(id, userId, cancellationToken) switch
        {
            LeaveResult.NotFound => NotFound(),
            LeaveResult.Owner => Problem(statusCode: StatusCodes.Status409Conflict,
                title: "Владелец не может выйти из сообщества."),
            LeaveResult.Left => NoContent(),
            _ => throw new InvalidOperationException()
        };
    }
}

/// <summary>Роль и право публикации пользователя текущей сессии.</summary>
public sealed record MembershipResponse(string Role, bool CanPublish);
