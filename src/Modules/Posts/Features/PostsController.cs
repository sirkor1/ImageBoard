using System.ComponentModel.DataAnnotations;
using System.Globalization;
using System.Text;
using System.Text.Json.Serialization;
using ImageBoard.Modules.Communities.Contracts;
using ImageBoard.Modules.Identity.Contracts;
using ImageBoard.Modules.Posts.Persistence;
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
    [HttpPost(Name = "CreatePost")]
    [Authorize]
    [EndpointSummary("Опубликовать текст в своём профиле или сообществе")]
    [Consumes("application/json", "application/*+json")]
    [ProducesResponseType<CreatePostResponse>(StatusCodes.Status201Created)]
    [ProducesResponseType<ValidationProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status401Unauthorized)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status403Forbidden)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status415UnsupportedMediaType)]
    public async Task<ActionResult<CreatePostResponse>> CreateAsync(
        [FromBody] CreatePostRequest request, CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } authorId)
        {
            return Unauthorized();
        }

        var id = await posts.CreateAsync(authorId, request, cancellationToken);
        return id is { } postId
            ? CreatedAtRoute("GetPost", new { id = postId }, new CreatePostResponse(postId))
            : Problem(statusCode: StatusCodes.Status403Forbidden, title: "Публикация в этом сообществе недоступна.");
    }

    [HttpGet("personal/{authorId:guid}", Name = "ListPersonalPosts")]
    [AllowAnonymous]
    [EndpointSummary("Последние публичные посты автора без сообщества")]
    [ProducesResponseType<PersonalPostResponse[]>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status404NotFound)]
    public async Task<ActionResult<PersonalPostResponse[]>> ListPersonalAsync(
        Guid authorId, CancellationToken cancellationToken)
    {
        var result = await posts.ListPersonalAsync(authorId, cancellationToken);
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

/// <summary>Текст и место публикации. Явный null означает профиль пользователя текущей сессии.</summary>
public sealed record CreatePostRequest(
    [property: JsonRequired] Guid? CommunityId,
    [Required, StringLength(Post.TextMaxLength)] string Text) : IValidatableObject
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

/// <summary>Ссылка на публичный профиль автора.</summary>
public sealed record PostAuthor(Guid UserId, string DisplayName);

/// <summary>Публикация, доступная читателю по прямой ссылке.</summary>
public sealed record PostResponse(
    Guid Id, string Text, DateTimeOffset PublishedAt, PostAuthor Author, CommunitySummary? Community);

/// <summary>Ссылка и начало текста личной публикации в публичном профиле.</summary>
public sealed record PersonalPostResponse(Guid Id, string Preview, DateTimeOffset PublishedAt);
