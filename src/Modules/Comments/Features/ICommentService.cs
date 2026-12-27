namespace ImageBoard.Modules.Comments.Features;

public interface ICommentService
{
    Task<CreateCommentResult> CreateAsync(Guid postId, Guid authorId, Guid? expectedUserId,
        CreateCommentInput input, CancellationToken cancellationToken);
    Task<CommentDetails?> GetAsync(Guid postId, Guid commentId, CancellationToken cancellationToken);
    Task<CommentDetails[]?> ReadContextAsync(Guid postId, Guid commentId, CancellationToken cancellationToken);
    Task<CommentPageResult> ReadPageAsync(Guid postId, Guid? parentId, string? limit, string? cursor,
        CancellationToken cancellationToken);
    Task<CommentRejection?> DeleteAsync(Guid postId, Guid commentId, Guid authorId, Guid expectedUserId,
        CancellationToken cancellationToken);
    Task<CommentDetails[]?> ListAsync(Guid postId, CancellationToken cancellationToken);
}
