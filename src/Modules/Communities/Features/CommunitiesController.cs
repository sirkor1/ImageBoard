using System.ComponentModel.DataAnnotations;
using ImageBoard.Modules.Communities.Persistence;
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

        var id = await communities.CreateAsync(creatorId, request.Name, request.Rules, cancellationToken);
        return id is { } communityId
            ? CreatedAtRoute("GetCommunity", new { id = communityId }, new CreateCommunityResponse(communityId))
            : Problem(statusCode: StatusCodes.Status409Conflict, title: "Сообщество с таким названием уже существует.");
    }

    [HttpGet("{id:guid}", Name = "GetCommunity")]
    [AllowAnonymous]
    [EndpointSummary("Получить название и правила сообщества")]
    [ProducesResponseType<CommunityResponse>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status404NotFound)]
    public async Task<ActionResult<CommunityResponse>> GetAsync(Guid id, CancellationToken cancellationToken)
    {
        var community = await communities.GetAsync(id, cancellationToken);
        return community is null ? NotFound() : Ok(community);
    }
}

/// <summary>Название и локальные правила нового сообщества.</summary>
public sealed record CreateCommunityRequest(
    [Required, StringLength(Community.NameMaxLength), RegularExpression(@"[^\0\r\n\u0085\u2028\u2029]+")] string Name,
    [Required, StringLength(Community.RulesMaxLength), RegularExpression(@"[^\0]+")] string Rules);

/// <summary>Идентификатор созданного сообщества.</summary>
public sealed record CreateCommunityResponse(Guid Id);

/// <summary>Данные сообщества, доступные любому посетителю.</summary>
public sealed record CommunityResponse(Guid Id, string Name, string Rules);
