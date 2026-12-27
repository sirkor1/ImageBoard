using ImageBoard.Modules.Identity.Contracts;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

namespace ImageBoard.Modules.Voting.Features;

[ApiController]
[Route("api/votes/{kind}")]
[ResponseCache(Location = ResponseCacheLocation.None, NoStore = true)]
[Consumes("application/json", "application/*+json")]
[ProducesResponseType<ValidationProblemDetails>(StatusCodes.Status400BadRequest)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status404NotFound)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status415UnsupportedMediaType)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status500InternalServerError)]
public sealed class VotesController(IVoteQueue queue, ICurrentUser currentUser) : ControllerBase
{
    [HttpPut("{id:guid}", Name = "SetVote")]
    [Authorize]
    [ProducesResponseType(StatusCodes.Status202Accepted)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status503ServiceUnavailable)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status401Unauthorized)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status409Conflict)]
    public IActionResult Set(string kind, Guid id, [FromBody] SetVoteRequest request)
    {
        if (currentUser.UserId is not { } userId) return Unauthorized();
        if (kind is not ("post" or "comment")) return NotFound();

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

        var rejection = queue.Enqueue(kind, id, userId, expectedUserId, request.Value);
        if (rejection == VoteRejection.QueueFull)
            return Problem(statusCode: StatusCodes.Status503ServiceUnavailable, title: "Очередь голосов недоступна.");
        if (rejection == VoteRejection.AccountChanged)
            return Problem(statusCode: StatusCodes.Status409Conflict, title: "Аккаунт изменился. Голос не учтён.",
                extensions: new Dictionary<string, object?> { ["code"] = "account_changed" });
        return Accepted();
    }

    [HttpPost("summary", Name = "GetVoteSummaries")]
    // Без обязательного входа. AllowAnonymous в Identity отключает даже проверку переданной cookie.
    [ProducesResponseType<VotePageResponse>(StatusCodes.Status200OK)]
    public async Task<ActionResult<VotePageResponse>> ReadAsync(
        string kind, [FromBody] VotePageRequest request, [FromServices] IVotingService votes,
        CancellationToken cancellationToken)
    {
        if (kind is not ("post" or "comment")) return NotFound();
        var userId = currentUser.UserId;
        var items = await votes.ReadAsync(kind, request.Ids, userId, cancellationToken);
        return Ok(new VotePageResponse(userId, items));
    }
}
