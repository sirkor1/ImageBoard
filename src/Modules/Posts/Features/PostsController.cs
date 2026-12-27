using System.ComponentModel.DataAnnotations;
using System.Globalization;
using System.Text;
using System.Text.Json.Serialization;
using ImageBoard.Modules.Communities.Contracts;
using ImageBoard.Modules.Identity.Contracts;
using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Modules.Posts.Domain;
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

        var result = await posts.CreateAsync(authorId, expectedUserId, request, cancellationToken);
        if (result.Id is { } id)
        {
            return CreatedAtRoute("GetPost", new { id }, new CreatePostResponse(id));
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
        PostCursor? before = null;
        var times = Request.Query[nameof(beforePublishedAt)];
        var ids = Request.Query[nameof(beforeId)];
        if (times.Count != 0 || ids.Count != 0)
        {
            if (times.Count != 1 || ids.Count != 1 || beforeId is not { } id || id == Guid.Empty ||
                !DateTimeOffset.TryParseExact(beforePublishedAt, CursorTimeFormats, CultureInfo.InvariantCulture,
                    DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out var time))
            {
                ModelState.AddModelError(string.Empty, "Укажите время с часовым поясом и ID последнего поста по одному разу.");
                return ValidationProblem(ModelState);
            }

            before = new(time, id);
        }

        var result = await posts.ListAuthorAsync(authorId, before, cancellationToken);
        return result is null ? NotFound() : Ok(result);
    }

    [HttpGet("{id:guid}", Name = "GetPost")]
    [AllowAnonymous]
    [EndpointSummary("Прочитать доступный пост по ссылке")]
    [ProducesResponseType<PostResponse>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status404NotFound)]
    public async Task<ActionResult<PostResponse>> GetAsync(Guid id, CancellationToken cancellationToken)
    {
        var post = await posts.GetAsync(id, cancellationToken);
        return post is null ? NotFound() : Ok(post);
    }
}

/// <summary>Текст и место публикации. Явный null означает публикацию без сообщества.</summary>
public sealed record CreatePostRequest(
    [property: JsonRequired] Guid? CommunityId,
    [Required, StringLength(PostLimits.TextMaxLength)] string Text) : IValidatableObject
{
    public IEnumerable<ValidationResult> Validate(ValidationContext validationContext)
    {
        if (CommunityId == Guid.Empty)
        {
            yield return new("Выберите место публикации.", [nameof(CommunityId)]);
        }

        if (Text.AsSpan().ContainsAny('\0', '\uFFFE') || !Text.EnumerateRunes().Any(rune =>
            !Rune.IsWhiteSpace(rune) && Rune.GetUnicodeCategory(rune) is not (UnicodeCategory.Control or UnicodeCategory.Format)))
        {
            yield return new("Укажите текст поста.", [nameof(Text)]);
        }
    }
}

/// <summary>Идентификатор опубликованного поста.</summary>
public sealed record CreatePostResponse(Guid Id);

/// <summary>Публикация, доступная читателю по прямой ссылке.</summary>
public sealed record PostResponse(
    Guid Id, string Text, DateTimeOffset PublishedAt, PostAuthor Author, CommunitySummary? Community);

/// <summary>Начало публикации и ссылки на пост и его сообщество в профиле автора.</summary>
public sealed record AuthorPost(Guid Id, string Preview, DateTimeOffset PublishedAt, PostCommunity? Community);

/// <summary>Порция доступных постов одного автора, начиная с самых новых.</summary>
public sealed record AuthorPostsPage(IReadOnlyList<AuthorPost> Items, bool HasMore);
