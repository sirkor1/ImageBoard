using ImageBoard.Modules.Identity.Contracts;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

namespace ImageBoard.Modules.Moderation.Features;

[ApiController]
[Authorize]
[Route("api/moderation")]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status400BadRequest)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status401Unauthorized)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status409Conflict)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status500InternalServerError)]
public sealed class ReportsController(IReportService reports, ICurrentUser currentUser) : ControllerBase
{
    [HttpGet("access", Name = "GetModerationAccess")]
    [EndpointSummary("Проверить право открыть очередь жалоб")]
    [ProducesResponseType<ReportAccess>(StatusCodes.Status200OK)]
    public IActionResult Access()
    {
        if (currentUser.UserId is not { } userId) return Unauthorized();
        if (!TryExpectedUser(out var expected)) return BadRequest();
        var result = reports.Access(userId, expected);
        return result.Rejection is { } rejection ? Reject(rejection) : Ok(result.Value);
    }

    [HttpPost("reports", Name = "SubmitReport")]
    [EndpointSummary("Пожаловаться на пост или комментарий")]
    [Consumes("application/json", "application/*+json")]
    [ProducesResponseType<ReportReceiptResponse>(StatusCodes.Status201Created)]
    [ProducesResponseType<ReportReceiptResponse>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status404NotFound)]
    public async Task<IActionResult> SubmitAsync([FromBody] SubmitReportRequest request, CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } userId) return Unauthorized();
        if (!TryExpectedUser(out var expected)) return BadRequest();
        var result = await reports.SubmitAsync(userId, expected, request.TargetType, request.TargetId,
            request.Reason, cancellationToken);
        if (result.Rejection is { } rejection) return Reject(rejection);
        var receipt = result.Value!;
        return StatusCode(receipt.Created ? StatusCodes.Status201Created : StatusCodes.Status200OK,
            new ReportReceiptResponse(receipt.Id));
    }

    [HttpGet("reports", Name = "GetPendingReports")]
    [EndpointSummary("Открыть очередь жалоб, ожидающих рассмотрения")]
    [ProducesResponseType<ReportPage>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status403Forbidden)]
    public async Task<IActionResult> QueueAsync(CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } userId) return Unauthorized();
        if (!TryExpectedUser(out var expected)) return BadRequest();
        var values = Request.Query["cursor"];
        var cursor = values.Count switch { 0 => null, 1 => values[0], _ => "" };
        var result = await reports.QueueAsync(userId, expected, cursor, cancellationToken);
        return result.Rejection is { } rejection ? Reject(rejection) : Ok(result.Value);
    }

    [HttpGet("reports/{id}/decision", Name = "GetReportDecision")]
    [EndpointSummary("Прочитать решение по жалобе")]
    [ProducesResponseType<DecisionDetails>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status403Forbidden)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status404NotFound)]
    public async Task<IActionResult> DecisionAsync(Guid id, CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } userId) return Unauthorized();
        if (!TryExpectedUser(out var expected)) return BadRequest();
        var result = await reports.DecisionAsync(userId, expected, id, cancellationToken);
        return result.Rejection is { } rejection ? Reject(rejection) : Ok(result.Value);
    }

    [HttpPut("reports/{id}/decision", Name = "MakeReportDecision")]
    [EndpointSummary("Отклонить жалобу или скрыть материал")]
    [Consumes("application/json", "application/*+json")]
    [ProducesResponseType(StatusCodes.Status204NoContent)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status403Forbidden)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status404NotFound)]
    public async Task<IActionResult> DecideAsync(Guid id, [FromBody] MakeDecisionRequest request,
        CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } userId) return Unauthorized();
        if (!TryExpectedUser(out var expected) || !expected.HasValue) return BadRequest();
        var result = await reports.DecideAsync(userId, expected.Value, id, request.Action, cancellationToken);
        return result is { } rejection ? Reject(rejection) : NoContent();
    }

    private bool TryExpectedUser(out Guid? expected)
    {
        expected = null;
        if (!Request.Headers.TryGetValue("X-Expected-User-Id", out var values)) return true;
        if (values.Count != 1 || !Guid.TryParseExact(values[0], "D", out var id) || id == Guid.Empty) return false;
        expected = id;
        return true;
    }

    private IActionResult Reject(ReportRejection reason) => reason switch
    {
        ReportRejection.NotFound => NotFound(),
        ReportRejection.Forbidden => Problem(statusCode: StatusCodes.Status403Forbidden, title: "Нет доступа к модерации."),
        ReportRejection.DecisionConflict => Problem(statusCode: StatusCodes.Status409Conflict, title: "Уже принято другое решение.",
            extensions: new Dictionary<string, object?> { ["code"] = "decision_conflict" }),
        ReportRejection.AccountChanged => Problem(statusCode: StatusCodes.Status409Conflict, title: "Аккаунт изменился.",
            extensions: new Dictionary<string, object?> { ["code"] = "account_changed" }),
        _ => BadRequest()
    };
}
