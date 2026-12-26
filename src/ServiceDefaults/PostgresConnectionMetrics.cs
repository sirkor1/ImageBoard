using System.Diagnostics.Metrics;
using ImageBoard.Observability;

namespace ImageBoard.ServiceDefaults;

// Npgsql отдаёт абсолютное значение для каждого пула. Если просто убрать имя пула
// через View, SDK сохранит последнее значение. Складываем снимки до передачи в SDK.
internal sealed class PostgresConnectionMetrics : IDisposable
{
    internal const string MeterName = "ImageBoard.PostgreSQL";
    internal const string Count = "db.client.connection.count";
    internal const string Max = "db.client.connection.max";
    private const string State = "db.client.connection.state";

    private readonly Meter meter = new(MeterName);
    private readonly MeterListener connections = new();
    private readonly MeterListener limits = new();

    public PostgresConnectionMetrics()
    {
        Register(connections, Count);
        Register(limits, Max);
    }

    private void Register(MeterListener listener, string name)
    {
        long idle = 0, used = 0, maximum = 0;
        var observed = false;
        listener.InstrumentPublished = (instrument, owner) =>
        {
            if (instrument.Meter.Name == "Npgsql" && instrument.Name == name && instrument.IsObservable)
            {
                owner.EnableMeasurementEvents(instrument);
            }
        };
        listener.SetMeasurementEventCallback<int>((_, value, tags, _) =>
        {
            observed = true;
            if (name == Max)
            {
                maximum += value;
                return;
            }

            foreach (var tag in tags)
            {
                if (tag is { Key: State, Value: "idle" })
                {
                    idle += value;
                }
                else if (tag is { Key: State, Value: "used" })
                {
                    used += value;
                }
            }
        });
        listener.Start();
        TelemetryGuard.TryCreate(() => meter.CreateObservableUpDownCounter<long>(name, Observe, "{connection}"));

        IEnumerable<Measurement<long>> Observe()
        {
            // Разные читатели SDK могут одновременно запросить снимок одного инструмента.
            lock (listener)
            {
                observed = false;
                idle = used = maximum = 0;
                listener.RecordObservableInstruments();
                if (!observed)
                {
                    return [];
                }

                return name == Max
                    ? [new(maximum)]
                    : [new(idle, new KeyValuePair<string, object?>(State, "idle")),
                       new(used, new KeyValuePair<string, object?>(State, "used"))];
            }
        }
    }

    public void Dispose()
    {
        meter.Dispose();
        connections.Dispose();
        limits.Dispose();
    }
}
