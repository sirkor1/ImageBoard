using System.Diagnostics;

namespace ImageBoard.Observability;

public sealed class OperationScope : IDisposable
{
    private readonly OperationObserver observer;
    private readonly string name;
    private readonly Activity? activity;
    private readonly long started = Stopwatch.GetTimestamp();
    private string outcome = "incomplete";
    private string? reason;
    private int disposed;

    internal OperationScope(OperationObserver observer, string name, Activity? activity)
    {
        this.observer = observer;
        this.name = name;
        this.activity = activity;
    }

    public void AddEvent(string name) => activity?.AddEvent(new ActivityEvent(name));

    public void Success() => outcome = "success";

    public void Rejected(string reason)
    {
        outcome = "rejected";
        this.reason = reason;
    }

    public void Cancelled() => outcome = "cancelled";

    public void Failure(Exception? exception = null)
    {
        outcome = "failed";
        activity?.SetStatus(ActivityStatusCode.Error);
        if (exception is not null)
        {
            activity?.SetTag("error.type", exception.GetType().FullName);
        }
    }

    public void Dispose()
    {
        if (Interlocked.Exchange(ref disposed, 1) != 0)
        {
            return;
        }

        var elapsed = Stopwatch.GetElapsedTime(started);
        if (activity is not null)
        {
            activity.SetTag("imageboard.outcome", outcome);
            if (reason is not null)
            {
                activity.SetTag("imageboard.reason", reason);
            }

            OperationObserver.Stop(activity);
        }

        observer.Record(name, outcome, reason, elapsed.TotalSeconds);
    }
}
