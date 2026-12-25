using System.Diagnostics;
using OpenTelemetry;

namespace ImageBoard.ServiceDefaults;

internal sealed class SafeTraceProcessor : BaseProcessor<Activity>
{
    // Activity.AddException материализует сообщение и стек до OnEnd. Подменяем их при записи.
    private readonly ActivityListener exceptions = new()
    {
        ShouldListenTo = source => source.Name is "Npgsql" or "Microsoft.AspNetCore",
        ExceptionRecorder = static (Activity _, Exception _, ref TagList tags) =>
        {
            tags.Clear();
            tags.Add("exception.message", "[redacted]");
            tags.Add("exception.stacktrace", "[redacted]");
        }
    };

    public SafeTraceProcessor() => ActivitySource.AddActivityListener(exceptions);

    public override void OnEnd(Activity activity)
    {
        // OTLP сериализует tracestate отдельно от тегов. Пустая строка исключает и наследование от родителя.
        activity.TraceStateString = string.Empty;
        if (activity.Source.Name == "Npgsql")
        {
            activity.DisplayName = activity.OperationName.StartsWith("CONNECT ", StringComparison.Ordinal)
                ? "postgresql.connect" : "postgresql.command";
            activity.SetStatus(activity.Status);
            foreach (var tag in activity.TagObjects.ToArray())
            {
                if (tag.Key is not ("db.system.name" or "db.operation.name" or "db.response.status_code" or "error.type"))
                {
                    activity.SetTag(tag.Key, null);
                }
            }
        }
        else if (activity.Kind == ActivityKind.Server)
        {
            activity.SetStatus(activity.Status);
            foreach (var tag in activity.TagObjects.ToArray())
            {
                if (tag.Key is not ("http.request.method" or "http.response.status_code" or "http.route"
                    or "network.protocol.version" or "url.scheme" or "error.type"))
                {
                    activity.SetTag(tag.Key, null);
                }
            }
        }
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            exceptions.Dispose();
        }

        base.Dispose(disposing);
    }
}
