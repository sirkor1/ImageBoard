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
    [ProducesResponseType<CommentDetails[]>(StatusCodes.Status200OK)]
    public async Task<ActionResult<CommentDetails[]>> ListAsync(Guid postId, CancellationToken cancellationToken)
    {
        var items = await comments.ListAsync(postId, cancellationToken);
        return items is null ? NotFound() : Ok(items);
    }

    [HttpGet("context", Name = "GetCommentContext")]
    [AllowAnonymous]
    [EndpointSummary("Прочитать путь от указанной реплики к корню")]
    [ProducesResponseType<CommentDetails[]>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status400BadRequest)]
    public async Task<ActionResult<CommentDetails[]>> ContextAsync(Guid postId, CancellationToken cancellationToken)
    {
        if (!Guid.TryParseExact(Parameter("commentId"), "D", out var id))
            return Problem(statusCode: StatusCodes.Status400BadRequest, title: "Укажите один UUID комментария.");
        var items = await comments.ReadContextAsync(postId, id, cancellationToken);
        return items is null ? NotFound() : Ok(items);
    }

    [HttpGet("page", Name = "GetCommentPage")]
    [AllowAnonymous]
    [EndpointSummary("Прочитать страницу корней или прямых ответов")]
    [ProducesResponseType<CommentPage>(StatusCodes.Status200OK)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status400BadRequest)]
    public async Task<ActionResult<CommentPage>> PageAsync(Guid postId, CancellationToken cancellationToken)
    {
        Guid? parentId = null;
        if (Parameter("parentId") is { } parent)
        {
            if (!Guid.TryParseExact(parent, "D", out var id))
                return Problem(statusCode: StatusCodes.Status400BadRequest, title: "Укажите один UUID родителя.");
            parentId = id;
        }

        var result = await comments.ReadPageAsync(postId, parentId, Parameter("limit"), Parameter("cursor"), cancellationToken);
        if (result.Rejection is CommentRejection.InvalidCursor or CommentRejection.InvalidLimit)
            return Problem(statusCode: StatusCodes.Status400BadRequest, title: "Некорректный курсор или размер страницы.");
        return result.Page is { } page ? Ok(page) : NotFound();
    }

    private string? Parameter(string name)
    {
        var values = Request.Query[name];
        return values.Count switch { 0 => null, 1 => values[0], _ => "" };
    }

    [HttpGet("{commentId:guid}", Name = "GetComment")]
    [AllowAnonymous]
    [EndpointSummary("Прочитать одну реплику доступного поста")]
    [ProducesResponseType<CommentDetails>(StatusCodes.Status200OK)]
    public async Task<ActionResult<CommentDetails>> GetAsync(
        Guid postId, Guid commentId, CancellationToken cancellationToken)
    {
        var item = await comments.GetAsync(postId, commentId, cancellationToken);
        return item is null ? NotFound() : Ok(item);
    }

    [HttpPost(Name = "CreateComment")]
    [Authorize]
    [EndpointSummary("Оставить комментарий или ответ от имени текущего пользователя")]
    [Consumes("application/json", "application/*+json")]
    [ProducesResponseType<CommentDetails>(StatusCodes.Status201Created)]
    [ProducesResponseType<ValidationProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status401Unauthorized)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status409Conflict)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status415UnsupportedMediaType)]
    public async Task<ActionResult<CommentDetails>> CreateAsync(
        Guid postId, [FromBody] CreateCommentRequest request, CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } authorId) return Unauthorized();

        var expectedUserId = ExpectedUser(required: false);
        if (!ModelState.IsValid) return ValidationProblem(ModelState);

        var input = new CreateCommentInput(request.Text, request.ParentId);
        var result = await comments.CreateAsync(postId, authorId, expectedUserId, input, cancellationToken);
        if (result.Rejection == CommentRejection.AccountChanged)
        {
            return Problem(statusCode: StatusCodes.Status409Conflict, title: "Аккаунт изменился. Комментарий не отправлен.");
        }
        if (result.Rejection == CommentRejection.DepthLimit)
        {
            ModelState.AddModelError("parentId", "Достигнута максимальная глубина ответов.");
            return ValidationProblem(ModelState);
        }
        return result.Item is { } item ? Created($"/api/posts/{postId}/comments/{item.Id}", item) : NotFound();
    }

    [HttpDelete("{commentId:guid}", Name = "DeleteOwnComment")]
    [Authorize]
    [EndpointSummary("Удалить текст своего комментария, сохранив ветку")]
    [ProducesResponseType(StatusCodes.Status204NoContent)]
    [ProducesResponseType<ValidationProblemDetails>(StatusCodes.Status400BadRequest)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status401Unauthorized)]
    [ProducesResponseType<ProblemDetails>(StatusCodes.Status409Conflict)]
    public async Task<IActionResult> DeleteAsync(Guid postId, Guid commentId, CancellationToken cancellationToken)
    {
        if (currentUser.UserId is not { } authorId) return Unauthorized();
        if (ExpectedUser(required: true) is not { } expectedUserId) return ValidationProblem(ModelState);
        var rejection = await comments.DeleteAsync(postId, commentId, authorId, expectedUserId, cancellationToken);
        return rejection switch
        {
            null => NoContent(),
            CommentRejection.AccountChanged => Problem(statusCode: StatusCodes.Status409Conflict,
                title: "Аккаунт изменился. Комментарий не удалён."),
            _ => NotFound()
        };
    }

    private Guid? ExpectedUser(bool required)
    {
        const string header = "X-Expected-User-Id";
        if (!Request.Headers.TryGetValue(header, out var value) && !required) return null;
        if (Guid.TryParseExact(value.ToString(), "D", out var id)) return id;
        ModelState.AddModelError(header, "Укажите один UUID пользователя.");
        return null;
    }
}
