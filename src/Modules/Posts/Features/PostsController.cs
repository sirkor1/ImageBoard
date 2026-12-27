using System.Globalization;
using ImageBoard.Modules.Identity.Contracts;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

namespace ImageBoard.Modules.Posts.Features;

[ApiController]
[Route("api/posts")]
[ResponseCache(Location = ResponseCacheLocation.None, NoStore = true)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status500InternalServerError)]
public sealed class PostsController(IPostService posts, ICurrentUser currentUser) : ControllerBase
{
    private static readonly string[] CursorTimeFormats =
        ["yyyy-MM-dd'T'HH:mm:ss.FFFFFFF'Z'", "yyyy-MM-dd'T'HH:mm:ss.FFFFFFFzzz"];

    [HttpPost(Name = "CreatePost")]
    [Authorize]
    [EndpointSummary("Опубликовать текст в сообществе или без него")]
    [Consumes("application/json", "application/*+json")]
    [ProducesResponseType<CreatePostResponse>(StatusCodes.Status201Created)]
    [ProducesResponseType<ValidationProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status401Unauthorized)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status403Forbidden)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status409Conflict)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status415UnsupportedMediaType)]
    public async Task<ActionResult<CreatePostResponse>> CreateAsync(
        [FromBody] CreatePostRequest request, CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } authorId)
        {
            return Unauthorized();
        }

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

        var input = new CreatePostInput(request.Text, request.CommunityId, request.Tags);
        var result = await posts.CreateAsync(authorId, expectedUserId, input, cancellationToken);
        if (result.Id is { } id)
        {
            return CreatedAtRoute("GetPost", new { id }, new CreatePostResponse(id));
        }
        if (result.Rejection == PostRejection.InvalidTags)
        {
            ModelState.AddModelError("tags", "Укажите до пяти тегов длиной от 1 до 32 символов.");
            return ValidationProblem(ModelState);
        }
        if (result.Rejection == PostRejection.PublishingDenied)
        {
            return Problem(statusCode: StatusCodes.Status403Forbidden, title: "Публикация в этом сообществе недоступна.");
        }
        return Problem(statusCode: StatusCodes.Status409Conflict, title: "Аккаунт изменился. Пост не опубликован.",
            extensions: new Dictionary<string, object?> { ["code"] = "account_changed" });
    }

    [HttpGet("author/{authorId:guid}", Name = "ListAuthorPosts")]
    [AllowAnonymous]
    [EndpointSummary("Доступные читателю посты автора в сообществах и вне их")]
    [ProducesResponseType<AuthorPostsPage>(StatusCodes.Status200OK)]
    [ProducesResponseType<ValidationProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status404NotFound)]
    public async Task<ActionResult<AuthorPostsPage>> ListAuthorAsync(
        Guid authorId, [FromQuery] string? beforePublishedAt, [FromQuery] Guid? beforeId,
        CancellationToken cancellationToken)
    {
        if (!TryReadCursor(beforePublishedAt, beforeId, out var before)) return ValidationProblem(ModelState);
        var result = await posts.ListAuthorAsync(authorId, before, cancellationToken);
        return result is null ? NotFound() : Ok(result);
    }

    [HttpGet("community/{communityId:guid}", Name = "ListCommunityPosts")]
    [AllowAnonymous]
    [EndpointSummary("Доступные читателю посты сообщества")]
    [ProducesResponseType<CommunityPostsPage>(StatusCodes.Status200OK)]
    [ProducesResponseType<ValidationProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status404NotFound)]
    public async Task<ActionResult<CommunityPostsPage>> ListCommunityAsync(
        Guid communityId, [FromQuery] string? beforePublishedAt, [FromQuery] Guid? beforeId,
        CancellationToken cancellationToken)
    {
        if (!TryReadCursor(beforePublishedAt, beforeId, out var before)) return ValidationProblem(ModelState);
        var result = await posts.ListCommunityAsync(communityId, before, cancellationToken);
        return result is null ? NotFound() : Ok(result);
    }

    private bool TryReadCursor(string? beforePublishedAt, Guid? beforeId, out PostCursor? before)
    {
        before = null;
        var times = Request.Query[nameof(beforePublishedAt)];
        var ids = Request.Query[nameof(beforeId)];
        if (times.Count != 0 || ids.Count != 0)
        {
            if (times.Count != 1 || ids.Count != 1 || beforeId is not { } id || id == Guid.Empty ||
                !DateTimeOffset.TryParseExact(beforePublishedAt, CursorTimeFormats, CultureInfo.InvariantCulture,
                    DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out var time))
            {
                ModelState.AddModelError(string.Empty, "Укажите время с часовым поясом и ID последнего поста по одному разу.");
                return false;
            }

            before = new(time, id);
        }

        return true;
    }

    [HttpGet("{id:guid}", Name = "GetPost")]
    [AllowAnonymous]
    [EndpointSummary("Прочитать доступный пост по ссылке")]
    [ProducesResponseType<PostDetails>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status404NotFound)]
    public async Task<ActionResult<PostDetails>> GetAsync(Guid id, CancellationToken cancellationToken)
    {
        var post = await posts.GetAsync(id, cancellationToken);
        return post is null ? NotFound() : Ok(post);
    }
}
