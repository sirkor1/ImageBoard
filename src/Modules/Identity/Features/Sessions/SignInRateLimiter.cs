using System.Threading.RateLimiting;

namespace ImageBoard.Modules.Identity.Features.Sessions;

internal sealed class SignInRateLimiter : IDisposable
{
    private static readonly TimeSpan WindowLength = TimeSpan.FromMinutes(1);

    private readonly PartitionedRateLimiter<string> limiter = PartitionedRateLimiter.Create<string, string>(
        normalizedUsername => RateLimitPartition.GetFixedWindowLimiter(normalizedUsername, _ => new()
        {
            PermitLimit = 15,
            Window = WindowLength,
            QueueLimit = 0
        }));

    public TimeSpan? AcquireOrGetRetryAfter(string normalizedUsername)
    {
        using var lease = limiter.AttemptAcquire(normalizedUsername);
        if (lease.IsAcquired)
        {
            return null;
        }

        return lease.TryGetMetadata(MetadataName.RetryAfter, out var retryAfter) ? retryAfter : WindowLength;
    }

    public void Dispose() => limiter.Dispose();
}
