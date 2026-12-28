using System.Diagnostics.Metrics;
using ImageBoard.Observability;

namespace ImageBoard.Modules.Feed;

internal sealed class FeedMetrics(IMeterFactory meters)
{
    private readonly Histogram<long>? candidates = TelemetryGuard.TryCreate(() =>
        meters.Create(OperationObserver.SourceName).CreateHistogram<long>("imageboard.feed.candidates"));
    private readonly Histogram<long>? batches = TelemetryGuard.TryCreate(() =>
        meters.Create(OperationObserver.SourceName).CreateHistogram<long>("imageboard.feed.batches"));

    internal void RecordScan(string feed, int scanned, int portions, bool empty) =>
        TelemetryGuard.Write((candidates, batches, feed, scanned, portions, empty), static e =>
        {
            var name = new KeyValuePair<string, object?>("feed", e.feed);
            var result = new KeyValuePair<string, object?>("result", e.empty ? "empty" : "items");
            e.candidates?.Record(e.scanned, name, result);
            e.batches?.Record(e.portions, name, result);
        });

    private readonly Counter<long>? fallback = TelemetryGuard.TryCreate(() =>
        meters.Create(OperationObserver.SourceName).CreateCounter<long>("imageboard.feed.ignored_tags_fallback"));

    internal void RecordFallback(string reason) =>
        TelemetryGuard.Write((fallback, reason), static entry =>
            entry.fallback?.Add(1, new KeyValuePair<string, object?>("reason", entry.reason)));
}
