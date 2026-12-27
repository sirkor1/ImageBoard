namespace ImageBoard.Modules.Posts.Features;

public interface IPostService
{
    Task<CreatePostResult> CreateAsync(Guid authorId, Guid? expectedUserId, CreatePostInput input, CancellationToken cancellationToken);
    Task<PostDetails?> GetAsync(Guid id, CancellationToken cancellationToken);
    Task<AuthorPostsPage?> ListAuthorAsync(Guid authorId, PostCursor? before, CancellationToken cancellationToken);
    Task<CommunityPostsPage?> ListCommunityAsync(Guid communityId, PostCursor? before, CancellationToken cancellationToken);
}
