using System.ComponentModel.DataAnnotations;
using System.Text.Json.Serialization;
using ImageBoard.Modules.Identity.Contracts;
using ImageBoard.Modules.Users.Contracts;
using ImageBoard.Modules.Users.Domain;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

namespace ImageBoard.Modules.Users.Features.Profiles;

[ApiController]
[Route("api/users/{userId:guid}/profile")]
[ResponseCache(Location = ResponseCacheLocation.None, NoStore = true)]
public sealed class ProfilesController(UserProfiles profiles, ICurrentUser currentUser) : ControllerBase
{
    [HttpGet(Name = "GetUserProfile")]
    [AllowAnonymous]
    [EndpointSummary("Получить публичный профиль пользователя")]
    [ProducesResponseType<PublicProfile>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status404NotFound)]
    public async Task<ActionResult<PublicProfile>> GetAsync(Guid userId, CancellationToken cancellationToken)
    {
        var profile = await profiles.GetAsync(userId, cancellationToken);
        return profile is null ? NotFound() : Ok(profile);
    }

    [HttpPut(Name = "UpdateUserProfile")]
    [Authorize]
    [EndpointSummary("Изменить свой публичный профиль")]
    [Consumes("application/json", "application/*+json")]
    [ProducesResponseType<PublicProfile>(StatusCodes.Status200OK)]
    [ProducesResponseType<ValidationProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status401Unauthorized)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status403Forbidden)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status404NotFound)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status415UnsupportedMediaType)]
    public async Task<ActionResult<PublicProfile>> UpdateAsync(Guid userId, [FromBody] UpdateProfileRequest request,
        CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } ownerId)
        {
            return Unauthorized();
        }

        if (ownerId != userId)
        {
            return Forbid();
        }

        if (request.DisplayName?.Contains('\0') == true)
        {
            ModelState.AddModelError("displayName", "Отображаемое имя содержит нулевой символ.");
        }

        if (request.Bio?.Contains('\0') == true)
        {
            ModelState.AddModelError("bio", "Описание содержит нулевой символ.");
        }

        if (!ModelState.IsValid)
        {
            return ValidationProblem(ModelState);
        }

        var profile = await profiles.UpdateAsync(ownerId, request.DisplayName, request.Bio, cancellationToken);
        return profile is null ? NotFound() : Ok(profile);
    }
}

/// <summary>Отображаемое имя и описание для полной замены настроек публичного профиля.</summary>
public sealed record UpdateProfileRequest(
    [property: JsonRequired] [param: StringLength(ProfileLimits.DisplayNameMaxLength)] string? DisplayName,
    [property: JsonRequired] [param: StringLength(ProfileLimits.BioMaxLength)] string? Bio);
