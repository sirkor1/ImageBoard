using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

namespace ImageBoard.Modules.Feed.Features;

[ApiController]
[Route("api/feed")]
[ResponseCache(Location = ResponseCacheLocation.None, NoStore = true)]
public sealed class FeedController(IFreshFeed feed, IHotFeed hot) : ControllerBase
{
    [HttpGet("fresh", Name = "GetFreshFeed")]
    [AllowAnonymous]
    [EndpointSummary("Получить страницу ленты «Свежее»")]
    [ProducesResponseType<FeedPage>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status500InternalServerError)]
    public async Task<ActionResult<FeedPage>> GetFreshAsync(CancellationToken cancellationToken)
    {
        var page = await feed.ReadAsync(Parameter("cursor"), Parameter("limit"), cancellationToken);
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

    [HttpGet("hot", Name = "GetHotFeed")]
    [AllowAnonymous]
    [EndpointSummary("Получить страницу ленты «Горячее»")]
    [ProducesResponseType<FeedPage>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status410Gone)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status500InternalServerError)]
    public async Task<ActionResult<FeedPage>> GetHotAsync(CancellationToken cancellationToken)
    {
        var result = await hot.ReadAsync(Parameter("cursor"), Parameter("limit"), cancellationToken);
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
