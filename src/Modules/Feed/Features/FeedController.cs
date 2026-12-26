using ImageBoard.Modules.Posts.Contracts;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

namespace ImageBoard.Modules.Feed.Features;

[ApiController]
[Route("api/feed")]
[ResponseCache(Location = ResponseCacheLocation.None, NoStore = true)]
public sealed class FeedController(IFreshFeed feed) : ControllerBase
{
    [HttpGet("fresh", Name = "GetFreshFeed")]
    [AllowAnonymous]
    [EndpointSummary("Получить страницу ленты «Свежее»")]
    [ProducesResponseType<FreshFeedPage>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status500InternalServerError)]
    public async Task<ActionResult<FreshFeedPage>> GetFreshAsync(CancellationToken cancellationToken)
    {
        var page = await feed.ReadAsync(Parameter("cursor"), Parameter("limit"), cancellationToken);
        return page is null
            ? Problem(statusCode: StatusCodes.Status400BadRequest, title: "Некорректный курсор или размер страницы.")
            : Ok(page);
    }

    // Отличаем отсутствующий параметр от пустого и повторного.
    private string? Parameter(string name)
    {
        var values = Request.Query[name];
        return values.Count switch { 0 => null, 1 => values[0], _ => "" };
    }
}

/// <summary>Публикации от новых к старым. На последней странице курсор отсутствует.</summary>
public sealed record FreshFeedPage(IReadOnlyList<PostPreview> Items, string? NextCursor);
