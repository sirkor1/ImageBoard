using System.ComponentModel.DataAnnotations;
using System.Globalization;
using System.Text;
using System.Text.Json.Serialization;
using ImageBoard.Modules.Comments.Domain;
using ImageBoard.Modules.Identity.Contracts;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

namespace ImageBoard.Modules.Comments.Features;

[ApiController]
[Route("api/posts/{postId:guid}/comments")]
[ResponseCache(Location = ResponseCacheLocation.None, NoStore = true)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status404NotFound)]
[ProducesResponseType<ProblemDetails>(StatusCodes.Status500InternalServerError)]
public sealed class CommentsController(ICommentService comments, ICurrentUser currentUser) : ControllerBase
{
    [HttpGet(Name = "ListComments")]
    [AllowAnonymous]
    [EndpointSummary("Прочитать обсуждение доступного поста")]
    [ProducesResponseType<CommentResponse[]>(StatusCodes.Status200OK)]
    public async Task<ActionResult<CommentResponse[]>> ListAsync(Guid postId, CancellationToken cancellationToken)
    {
        var items = await comments.ListAsync(postId, cancellationToken);
        return items is null ? NotFound() : Ok(items);
    }

    [HttpGet("{commentId:guid}", Name = "GetComment")]
    [AllowAnonymous]
    [EndpointSummary("Прочитать одну реплику доступного поста")]
    [ProducesResponseType<CommentResponse>(StatusCodes.Status200OK)]
    public async Task<ActionResult<CommentResponse>> GetAsync(
        Guid postId, Guid commentId, CancellationToken cancellationToken)
    {
        var item = await comments.GetAsync(postId, commentId, cancellationToken);
        return item is null ? NotFound() : Ok(item);
    }

    [HttpPost(Name = "CreateComment")]
    [Authorize]
    [EndpointSummary("Оставить комментарий или ответ от имени текущего пользователя")]
    [Consumes("application/json", "application/*+json")]
    [ProducesResponseType<CommentResponse>(StatusCodes.Status201Created)]
    [ProducesResponseType<ValidationProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status401Unauthorized)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status409Conflict)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status415UnsupportedMediaType)]
    public async Task<ActionResult<CommentResponse>> CreateAsync(
        Guid postId, [FromBody] CreateCommentRequest request, CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } authorId) return Unauthorized();

        const string header = "X-Expected-User-Id";
        Guid? expectedUserId = null;
        if (Request.Headers.TryGetValue(header, out var value))
        {
            if (!Guid.TryParseExact(value.ToString(), "D", out var id))
            {
                ModelState.AddModelError(header, "Укажите один UUID пользователя.");
                return ValidationProblem(ModelState);
            }
            expectedUserId = id;
        }

        var result = await comments.CreateAsync(postId, authorId, expectedUserId, request, cancellationToken);
        if (result.Rejection == CommentRejection.AccountChanged)
        {
            return Problem(statusCode: StatusCodes.Status409Conflict, title: "Аккаунт изменился. Комментарий не отправлен.");
        }
        return result.Item is { } item ? Created($"/api/posts/{postId}/comments/{item.Id}", item) : NotFound();
    }
}

/// <summary>Текст комментария. Без родителя комментарий относится к самому посту.</summary>
[JsonUnmappedMemberHandling(JsonUnmappedMemberHandling.Disallow)]
public sealed record CreateCommentRequest(
    [Required, StringLength(CommentLimits.TextMaxLength)] string Text, Guid? ParentId) : IValidatableObject
{
    public IEnumerable<ValidationResult> Validate(ValidationContext validationContext)
    {
        if (Text.AsSpan().ContainsAny('\0', '\uFFFE') || !Text.EnumerateRunes().Any(rune =>
            !Rune.IsWhiteSpace(rune) && Rune.GetUnicodeCategory(rune) is not (UnicodeCategory.Control or UnicodeCategory.Format)))
        {
            yield return new("Укажите текст комментария.", [nameof(Text)]);
        }
    }
}

/// <summary>Публичные данные автора комментария.</summary>
public sealed record CommentAuthor(Guid UserId, string DisplayName);

/// <summary>Реплика в обсуждении и ссылка на исходный комментарий для ответа.</summary>
public sealed record CommentResponse(Guid Id, Guid? ParentId, string Text, DateTimeOffset CreatedAt, CommentAuthor Author);
