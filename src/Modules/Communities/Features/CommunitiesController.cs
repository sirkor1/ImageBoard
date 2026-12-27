using ImageBoard.Modules.Communities.Contracts;
using ImageBoard.Modules.Identity.Contracts;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

namespace ImageBoard.Modules.Communities.Features;

[ApiController]
[Route("api/communities")]
public sealed class CommunitiesController(CommunityService communities, ICurrentUser currentUser) : ControllerBase
{
    [HttpPost(Name = "CreateCommunity")]
    [Authorize]
    [EndpointSummary("Создать сообщество и назначить владельца")]
    [Consumes("application/json", "application/*+json")]
    [ProducesResponseType<CreateCommunityResponse>(StatusCodes.Status201Created)]
    [ProducesResponseType<ValidationProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status401Unauthorized)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status409Conflict)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status415UnsupportedMediaType)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status500InternalServerError)]
    public async Task<ActionResult<CreateCommunityResponse>> CreateAsync(
        [FromBody] CreateCommunityRequest request, CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } creatorId)
        {
            return Unauthorized();
        }

        const string header = "X-Expected-User-Id";
        Guid? expectedUserId = null;
        if (Request.Headers.TryGetValue(header, out var value))
        {
            if (value.Count != 1 || !Guid.TryParseExact(value[0], "D", out var expected) || expected == Guid.Empty)
            {
                ModelState.AddModelError(header, "Укажите один ненулевой UUID пользователя.");
                return ValidationProblem(ModelState);
            }
            expectedUserId = expected;
        }

        var result = await communities.CreateAsync(creatorId, expectedUserId, request.Name, request.Rules, cancellationToken);
        if (result.Id is { } id)
        {
            return CreatedAtRoute("GetCommunity", new { id }, new CreateCommunityResponse(id));
        }
        var taken = result.Rejection == CommunityRejection.NameTaken;
        return Problem(statusCode: StatusCodes.Status409Conflict,
            title: taken ? "Сообщество с таким названием уже существует." : "Аккаунт изменился. Сообщество не создано.",
            extensions: new Dictionary<string, object?> { ["code"] = taken ? "name_taken" : "account_changed" });
    }

    [HttpGet("publishable", Name = "ListPublishableCommunities")]
    [Authorize]
    [ResponseCache(Location = ResponseCacheLocation.None, NoStore = true)]
    [EndpointSummary("Список сообществ, в которых пользователь может публиковать")]
    [ProducesResponseType<CommunitySummary[]>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status401Unauthorized)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status500InternalServerError)]
    public async Task<ActionResult<CommunitySummary[]>> ListPublishableAsync(
        [FromServices] MembershipService memberships, CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } userId)
        {
            return Unauthorized();
        }

        return Ok(await memberships.ListPublishableAsync(userId, cancellationToken));
    }

    [HttpGet("{id:guid}", Name = "GetCommunity")]
    [AllowAnonymous]
    [EndpointSummary("Получить название и правила сообщества")]
    [ProducesResponseType<CommunityDetails>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status404NotFound)]
    public async Task<ActionResult<CommunityDetails>> GetAsync(Guid id, CancellationToken cancellationToken)
    {
        var community = await communities.GetAsync(id, cancellationToken);
        return community is null ? NotFound() : Ok(community);
    }
}
