using ImageBoard.Modules.Communities.Contracts;
using ImageBoard.Observability;
using Microsoft.Extensions.Configuration;

namespace ImageBoard.Modules.Communities.Features;

internal sealed class CommunityModeration(IConfiguration configuration, OperationObserver observer) : ICommunityModeration
{
    public Guid[] GetModeratedCommunities(Guid userId)
    {
        using var operation = observer.Start(CommunityOperation.ModerationScope.TelemetryName());
        var ids = new List<Guid>();
        foreach (var group in configuration.GetSection("Communities:ModeratorIds").GetChildren())
        {
            if (Guid.TryParseExact(group.Key, "D", out var communityId) && communityId != Guid.Empty &&
                group.GetChildren().Any(entry => Guid.TryParseExact(entry.Value, "D", out var id) && id != Guid.Empty && id == userId))
                ids.Add(communityId);
        }

        operation.Success();
        return ids.ToArray();
    }
}
