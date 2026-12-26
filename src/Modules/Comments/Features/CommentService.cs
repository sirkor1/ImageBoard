using ImageBoard.Modules.Comments.Persistence;
using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Modules.Users.Contracts;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Logging;
using Npgsql;

namespace ImageBoard.Modules.Comments.Features;

public enum CommentRejection { PostUnavailable, ParentNotFound, NotFound, AccountChanged }
public sealed record CreateCommentResult(CommentResponse? Item, CommentRejection? Rejection);

public interface ICommentService
{
    Task<CreateCommentResult> CreateAsync(Guid postId, Guid authorId, Guid? expectedUserId,
        CreateCommentRequest request, CancellationToken cancellationToken);
    Task<CommentResponse?> GetAsync(Guid postId, Guid commentId, CancellationToken cancellationToken);
    Task<CommentResponse[]?> ListAsync(Guid postId, CancellationToken cancellationToken);
}

internal sealed class CommentService(
    CommentsDbContext database,
    IPublicPosts posts,
    IPublicProfiles profiles,
    TimeProvider clock,
    OperationObserver observer,
    ILogger<CommentService> logger) : ICommentService
{
    public async Task<CreateCommentResult> CreateAsync(Guid postId, Guid authorId, Guid? expectedUserId,
        CreateCommentRequest request, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommentOperation.Create.TelemetryName());
        if (expectedUserId.HasValue && expectedUserId != authorId)
        {
            return Reject(CommentRejection.AccountChanged);
        }

        if (!await posts.CanReadAsync(postId, cancellationToken))
        {
            return Reject(CommentRejection.PostUnavailable);
        }

        if (request.ParentId is { } parentId && !await database.Comments.AnyAsync(
            row => row.PostId == postId && row.Id == parentId, cancellationToken))
        {
            return Reject(CommentRejection.ParentNotFound);
        }

        // Сбой чтения профиля не должен превращать уже зафиксированную запись в ошибку отправки.
        var authors = await profiles.GetDisplayNamesAsync([authorId], cancellationToken);
        var now = clock.GetUtcNow();
        var comment = new Comment
        {
            Id = Guid.NewGuid(),
            PostId = postId,
            ParentId = request.ParentId,
            AuthorId = authorId,
            Text = request.Text.Trim(),
            // Сохраняем ту же точность до микросекунд, с которой PostgreSQL вернёт время в GET.
            CreatedAt = now.AddTicks(-(now.Ticks % TimeSpan.TicksPerMicrosecond))
        };
        database.Comments.Add(comment);
        try
        {
            await database.SaveChangesAsync(cancellationToken);
        }
        catch (DbUpdateException error) when (error.InnerException is PostgresException
            { SqlState: PostgresErrorCodes.ForeignKeyViolation, ConstraintName: "fk_comments_parent" })
        {
            // Родитель мог исчезнуть после проверки.
            return Reject(CommentRejection.ParentNotFound);
        }

        operation.Success();
        TelemetryGuard.Write(logger, static log => log.CommentCreated());
        return new(ToResponse(comment, authors), null);

        CreateCommentResult Reject(CommentRejection rejection)
        {
            var reason = rejection.TelemetryName();
            operation.Rejected(reason);
            TelemetryGuard.Write((logger, reason), static entry => entry.logger.CommentRejected(entry.reason));
            return new(null, rejection);
        }
    }

    public async Task<CommentResponse?> GetAsync(Guid postId, Guid commentId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommentOperation.Get.TelemetryName());
        if (!await posts.CanReadAsync(postId, cancellationToken))
        {
            operation.Rejected(CommentRejection.PostUnavailable.TelemetryName());
            return null;
        }

        var row = await database.Comments.AsNoTracking().SingleOrDefaultAsync(
            item => item.PostId == postId && item.Id == commentId, cancellationToken);
        if (row is null)
        {
            operation.Rejected(CommentRejection.NotFound.TelemetryName());
            return null;
        }

        var authors = await profiles.GetDisplayNamesAsync([row.AuthorId], cancellationToken);
        var item = ToResponse(row, authors);
        operation.Success();
        return item;
    }

    public async Task<CommentResponse[]?> ListAsync(Guid postId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(CommentOperation.List.TelemetryName());
        if (!await posts.CanReadAsync(postId, cancellationToken))
        {
            operation.Rejected(CommentRejection.PostUnavailable.TelemetryName());
            return null;
        }

        var rows = await database.Comments.AsNoTracking().Where(row => row.PostId == postId)
            .OrderBy(row => row.CreatedAt).ThenBy(row => row.Id).ToArrayAsync(cancellationToken);
        if (rows.Length == 0)
        {
            operation.Success();
            return [];
        }

        var authors = await profiles.GetDisplayNamesAsync(
            rows.Select(row => row.AuthorId).Distinct().ToArray(), cancellationToken);
        var items = rows.Select(row => ToResponse(row, authors)).ToArray();
        operation.Success();
        return items;
    }

    private static CommentResponse ToResponse(Comment row, IReadOnlyDictionary<Guid, string> authors) =>
        new(row.Id, row.ParentId, row.Text, row.CreatedAt,
            new(row.AuthorId, authors.GetValueOrDefault(row.AuthorId) ?? "Автор недоступен"));
}
