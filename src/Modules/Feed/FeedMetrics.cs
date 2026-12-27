using System.Diagnostics.Metrics;
using ImageBoard.Observability;

namespace ImageBoard.Modules.Feed;

internal sealed class FeedMetrics(IMeterFactory meters)
{
    private readonly Counter<long>? fallback = TelemetryGuard.TryCreate(() =>
        meters.Create(OperationObserver.SourceName).CreateCounter<long>("imageboard.feed.ignored_tags_fallback"));

    internal void RecordFallback(string reason) =>
        TelemetryGuard.Write((fallback, reason), static entry =>
            entry.fallback?.Add(1, new KeyValuePair<string, object?>("reason", entry.reason)));
}
