using System.ComponentModel.DataAnnotations;
using System.Globalization;
using System.Text;
using ImageBoard.Modules.Communities.Contracts;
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
    [Required, StringLength(Community.NameMaxLength)] string Name,
    [Required, StringLength(Community.RulesMaxLength)] string Rules) : IValidatableObject
{
    public IEnumerable<ValidationResult> Validate(ValidationContext validationContext)
    {
        if (!HasContent(Name) || Name.AsSpan().ContainsAny("\r\n\v\f\u0085\u2028\u2029"))
        {
            yield return new("Укажите название в одну строку.", [nameof(Name)]);
        }

        if (!HasContent(Rules))
        {
            yield return new("Укажите текст правил.", [nameof(Rules)]);
        }
    }

    // PostgreSQL не принимает NUL, а Normalize() отклоняет U+FFFE.
    private static bool HasContent(string text) =>
        !text.AsSpan().ContainsAny('\0', '\uFFFE') && text.EnumerateRunes().Any(rune =>
            !Rune.IsWhiteSpace(rune) && Rune.GetUnicodeCategory(rune) is not (UnicodeCategory.Control or UnicodeCategory.Format));
}

/// <summary>Идентификатор созданного сообщества.</summary>
public sealed record CreateCommunityResponse(Guid Id);

/// <summary>Данные сообщества, доступные любому посетителю.</summary>
public sealed record CommunityResponse(Guid Id, string Name, string Rules);
