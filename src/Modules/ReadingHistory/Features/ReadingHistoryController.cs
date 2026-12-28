using ImageBoard.Modules.Identity.Contracts;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

namespace ImageBoard.Modules.ReadingHistory.Features;

[ApiController]
[Authorize]
[Route("api/reading-history")]
[ResponseCache(Location = ResponseCacheLocation.None, NoStore = true)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status400BadRequest)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status401Unauthorized)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status409Conflict)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status500InternalServerError)]
public sealed class ReadingHistoryController(ICurrentUser currentUser, IReadingHistory history, TimeProvider clock)
    : ControllerBase
{
    [HttpPost]
    [ProducesResponseType(StatusCodes.Status204NoContent)]
    public async Task<IActionResult> RecordAsync(RecordHistoryRequest request, CancellationToken token)
    {
        if (currentUser.UserId is not { } user) return Unauthorized();
        if (request.ExpectedUserId == Guid.Empty || request.Events is not { Length: >= 1 and <= 50 } ||
            request.Events.Any(e => e is null || e.PostId == Guid.Empty || e.Kind is not ("seen" or "viewed")
                || e.At == default))
            return BadRequest();

        var now = clock.GetUtcNow();
        var latest = now.AddMinutes(1);
        if (request.Events.Any(e => e!.At > latest))
            return Problem(statusCode: StatusCodes.Status400BadRequest, title: "Время события опережает серверное.",
                extensions: new Dictionary<string, object?> { ["code"] = "clock_skew", ["serverTime"] = now });

        var signals = request.Events.Select(e => new ReadingSignal(e!.PostId,
            e.Kind == "viewed" ? e.At.ToUniversalTime() : null)).ToArray();
        return await history.RecordAsync(user, request.ExpectedUserId, signals, token)
            ? NoContent() : Conflict();
    }

    [HttpGet]
    public async Task<ActionResult<HistoryPage>> ReadAsync(CancellationToken token)
    {
        if (currentUser.UserId is not { } user) return Unauthorized();
        if (Request.Headers.TryGetValue("X-Expected-User-Id", out var owner) &&
            (owner.Count != 1 || !Guid.TryParseExact(owner[0], "D", out var expected) || expected != user))
            return Conflict();
        var values = Request.Query["cursor"];
        var page = await history.ReadAsync(user, values.Count switch { 0 => null, 1 => values[0], _ => "" }, token);
        return page is null ? BadRequest() : Ok(page);
    }
}
