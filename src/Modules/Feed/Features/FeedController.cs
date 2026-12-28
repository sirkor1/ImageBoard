using System.Globalization;
using ImageBoard.Modules.Identity.Contracts;
using ImageBoard.Modules.Posts.Contracts;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

namespace ImageBoard.Modules.Feed.Features;

[ApiController]
[Route("api/feed")]
[ResponseCache(Location = ResponseCacheLocation.None, NoStore = true)]
public sealed class FeedController(IFreshFeed feed, IHotFeed hot, ICurrentUser user, TimeProvider clock) : ControllerBase
{
    // Только персонализируемые ответы. Подборка по тегу остаётся публичной.
    private void SetReader()
    {
        Response.Headers["X-Reading-User-Id"] = user.UserId?.ToString("D") ?? "guest";
        Response.Headers["X-Server-Time"] = clock.GetUtcNow().ToString("O", CultureInfo.InvariantCulture);
    }

    // Identity пропускает проверку cookie при AllowAnonymous. Она нужна во всех лентах, кроме темы.
    [HttpGet("fresh", Name = "GetFreshFeed")]
    [EndpointSummary("Получить страницу ленты «Свежее»")]
    [ProducesResponseType<FeedPage>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status500InternalServerError)]
    public async Task<ActionResult<FeedPage>> GetFreshAsync(CancellationToken cancellationToken)
    {
        var page = await feed.ReadAsync(Parameter("cursor"), Parameter("limit"), cancellationToken);
        if (page is not null) SetReader();
        return page is null
            ? Problem(statusCode: StatusCodes.Status400BadRequest, title: "Некорректный курсор или размер страницы.")
            : Ok(page);
    }

    [HttpGet("/api/posts/by-tag", Name = "GetPostsByTag")]
    [AllowAnonymous]
    [EndpointSummary("Открыть доступные посты с указанным тегом")]
    [ProducesResponseType<FeedPage>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status500InternalServerError)]
    public async Task<ActionResult<FeedPage>> GetByTagAsync(CancellationToken cancellationToken)
    {
        var page = await feed.ReadByTagAsync(Parameter("tag"), Parameter("cursor"), Parameter("limit"), cancellationToken);
        return page is null
            ? Problem(statusCode: StatusCodes.Status400BadRequest, title: "Некорректный тег, курсор или размер страницы.")
            : Ok(page);
    }

    [HttpGet("/api/posts/community/{communityId:guid}", Name = "ListCommunityPosts")]
    [EndpointSummary("Доступные читателю посты сообщества")]
    [ProducesResponseType<CommunityPostsPage>(StatusCodes.Status200OK)]
    [ProducesResponseType<ValidationProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status404NotFound)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status500InternalServerError)]
    public async Task<ActionResult<CommunityPostsPage>> ListCommunityAsync(
        Guid communityId, [FromQuery] string? beforePublishedAt, [FromQuery] Guid? beforeId,
        CancellationToken cancellationToken)
    {
        PostCursor? before = null;
        var times = Request.Query[nameof(beforePublishedAt)];
        var ids = Request.Query[nameof(beforeId)];
        if (Parameter("cursor") is { } cursor)
        {
            if (times.Count != 0 || ids.Count != 0 || (before = feed.DecodeCommunityCursor(communityId, cursor)) is null)
            {
                ModelState.AddModelError("cursor", "Некорректное продолжение списка сообщества.");
                return ValidationProblem(ModelState);
            }
        }
        else if ((times.Count != 0 || ids.Count != 0) &&
            (times.Count != 1 || ids.Count != 1 || !PostCursor.TryParse(beforePublishedAt, beforeId, out before)))
        {
            ModelState.AddModelError(string.Empty, "Укажите время с часовым поясом и ID последнего поста по одному разу.");
            return ValidationProblem(ModelState);
        }

        var result = await feed.ReadCommunityAsync(communityId, before, cancellationToken);
        if (result is not null) SetReader();
        return result is null ? NotFound() : Ok(result);
    }

    [HttpGet("hot", Name = "GetHotFeed")]
    [EndpointSummary("Получить страницу ленты «Горячее»")]
    [ProducesResponseType<FeedPage>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status410Gone)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status500InternalServerError)]
    public async Task<ActionResult<FeedPage>> GetHotAsync(CancellationToken cancellationToken)
    {
        var result = await hot.ReadAsync(Parameter("cursor"), Parameter("limit"), cancellationToken);
        if (result.Rejection is null) SetReader();
        return result.Rejection switch
        {
            null => Ok(result.Page),
            FeedRejection.SnapshotExpired => Problem(statusCode: StatusCodes.Status410Gone,
                title: "Снимок ленты больше недоступен. Обновите список."),
            _ => Problem(statusCode: StatusCodes.Status400BadRequest, title: "Некорректный курсор или размер страницы.")
        };
    }

    // Отличаем отсутствующий параметр от пустого и повторного.
    private string? Parameter(string name)
    {
        var values = Request.Query[name];
        return values.Count switch { 0 => null, 1 => values[0], _ => "" };
    }
}
