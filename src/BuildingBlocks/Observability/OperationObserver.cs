using System.Diagnostics;
using System.Diagnostics.Metrics;

namespace ImageBoard.Observability;

public sealed class OperationObserver : IDisposable
{
    public const string SourceName = "ImageBoard";
    private readonly ActivitySource? source = TelemetryGuard.TryCreate(static () => new ActivitySource(SourceName));
    private readonly Counter<long>? operations;
    private readonly Histogram<double>? duration;

    public OperationObserver(IMeterFactory meters)
    {
        var meter = TelemetryGuard.TryCreate(() => meters.Create(SourceName));
        if (meter is null)
        {
            return;
        }

        operations = TelemetryGuard.TryCreate(() => meter.CreateCounter<long>("imageboard.operations", "{operation}"));
        duration = TelemetryGuard.TryCreate(() =>
            meter.CreateHistogram<double>("imageboard.operation.duration", "s", advice: new()
            {
                HistogramBucketBoundaries = [0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30]
            }));
    }

    public OperationScope Start(string name)
    {
        Activity? activity = null;
        try
        {
            activity = source?.CreateActivity(name, ActivityKind.Internal);
            activity?.Start();
        }
        catch (Exception)
        {
            // ActivityStarted может выбросить исключение уже после смены Activity.Current.
            if (activity is not null)
            {
                Stop(activity);
                activity = null;
            }
        }

        return new(this, name, activity);
    }

    internal static void Stop(Activity activity)
    {
        TelemetryGuard.Write(activity, static span => span.Dispose());
        // Если ActivityStopped прервал Dispose, родитель ещё не восстановлен.
        if (ReferenceEquals(Activity.Current, activity))
        {
            TelemetryGuard.Write(activity.Parent, static parent => Activity.Current = parent);
        }
    }

    internal void Record(string name, string outcome, string? reason, double seconds)
    {
        TagList tags = new() { { "operation", name }, { "outcome", outcome } };
        if (reason is not null)
        {
            tags.Add("reason", reason);
        }

        TelemetryGuard.Write((operations, tags), static m => m.operations?.Add(1, m.tags));
        TelemetryGuard.Write((duration, seconds, tags), static m => m.duration?.Record(m.seconds, m.tags));
    }

    public void Dispose() => source?.Dispose();
}
