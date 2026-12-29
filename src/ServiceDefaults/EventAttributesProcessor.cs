using OpenTelemetry;
using OpenTelemetry.Logs;

namespace ImageBoard.ServiceDefaults;

internal sealed class EventAttributesProcessor : BaseProcessor<LogRecord>
{
    public override void OnEnd(LogRecord record)
    {
        // Loki 3.5.3 не отображает отдельное поле EventName протокола OTLP.
        if (record.EventId.Name is not { Length: > 0 } name) return;

        record.Attributes = [.. record.Attributes ?? [],
            new("event.name", name), new("event.id", record.EventId.Id)];
    }
}
