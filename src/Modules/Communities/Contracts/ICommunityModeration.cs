namespace ImageBoard.Modules.Communities.Contracts;

/// <summary>Явные назначения модератора, независимо от членства и права публикации.</summary>
public interface ICommunityModeration
{
    Guid[] GetModeratedCommunities(Guid userId);
}
