using ImageBoard.Modules.Identity.Contracts;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

namespace ImageBoard.Modules.Users.Features.IgnoredTags;

[ApiController]
[Authorize]
[Route("api/me/ignored-tags")]
[ResponseCache(Location = ResponseCacheLocation.None, NoStore = true)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status400BadRequest)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status401Unauthorized)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status409Conflict)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status500InternalServerError)]
public sealed class IgnoredTagsController(IgnoredTagService tags, ICurrentUser currentUser) : ControllerBase
{
    [HttpGet]
    public async Task<ActionResult<string[]>> ListAsync(CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } id) return Unauthorized();
        if (CheckAccount(id) is { } error) return error;
        return Ok(await tags.ReadAsync(id, cancellationToken));
    }

    [HttpPut("{key}")]
    [ProducesResponseType(StatusCodes.Status204NoContent)]
    public Task<IActionResult> AddAsync(string key, CancellationToken cancellationToken) =>
        SetAsync(key, true, cancellationToken);

    [HttpDelete("{key}")]
    [ProducesResponseType(StatusCodes.Status204NoContent)]
    public Task<IActionResult> RemoveAsync(string key, CancellationToken cancellationToken) =>
        SetAsync(key, false, cancellationToken);

    private async Task<IActionResult> SetAsync(string key, bool ignore, CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } id) return Unauthorized();
        if (CheckAccount(id) is { } error) return error;
        if (!await tags.SetAsync(id, key, ignore, cancellationToken))
            return Problem(statusCode: StatusCodes.Status400BadRequest, title: "Некорректный тег.");
        return NoContent();
    }

    private ActionResult? CheckAccount(Guid id)
    {
        if (!Request.Headers.TryGetValue("X-Expected-User-Id", out var values)) return null;
        if (values.Count != 1 || !Guid.TryParseExact(values[0], "D", out var expected) || expected == Guid.Empty)
            return BadRequest();
        return id == expected ? null : Problem(statusCode: StatusCodes.Status409Conflict, title: "Аккаунт изменился.");
    }
}
