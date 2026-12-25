using System.Diagnostics;
using System.Diagnostics.Metrics;

namespace ImageBoard.Observability;

public sealed class OperationObserver : IDisposable
{
    public const string SourceName = "ImageBoard";
    private readonly ActivitySource source = new(SourceName);
    private readonly Counter<long> operations;
    private readonly Histogram<double> duration;

    public OperationObserver(IMeterFactory meters)
    {
        var meter = meters.Create(SourceName);
        operations = meter.CreateCounter<long>("imageboard.operations", "{operation}");
        duration = meter.CreateHistogram<double>("imageboard.operation.duration", "s", advice: new()
        {
            HistogramBucketBoundaries = [0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30]
        });
    }

    public OperationScope Start(string name) => new(this, name, source.StartActivity(name));

    internal void Record(string name, string outcome, string? reason, double seconds)
    {
        TagList tags = new() { { "operation", name }, { "outcome", outcome } };
        if (reason is not null)
        {
            tags.Add("reason", reason);
        }

        operations.Add(1, tags);
        duration.Record(seconds, tags);
    }

    public void Dispose() => source.Dispose();
}
