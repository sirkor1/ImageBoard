using System.Collections.Concurrent;
using System.Diagnostics;
using System.Diagnostics.Metrics;
using Microsoft.AspNetCore.Hosting;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;
using OpenTelemetry;
using OpenTelemetry.Logs;
using OpenTelemetry.Metrics;
using OpenTelemetry.Trace;
using Xunit;

namespace ImageBoard.IntegrationTests;

// Источники Activity и Meter видны всему процессу. В том числе другим фабрикам API.
[CollectionDefinition("Telemetry", DisableParallelization = true)]
public sealed class TelemetryCollection;

internal sealed class FailingMetricListener : IDisposable
{
    private readonly MeterListener listener = new();
    public int Calls { get; private set; }

    public FailingMetricListener(string name)
    {
        listener.InstrumentPublished = (instrument, owner) =>
        {
            if (instrument.Meter.Name == "ImageBoard" && instrument.Name == name)
            {
                owner.EnableMeasurementEvents(instrument);
            }
        };
        listener.SetMeasurementEventCallback<long>((_, _, _, _) => Fail());
        listener.SetMeasurementEventCallback<double>((_, _, _, _) => Fail());
        listener.Start();
    }

    private void Fail()
    {
        Calls++;
        throw new InvalidOperationException("Metric listener failed");
    }

    public void Dispose() => listener.Dispose();
}

internal sealed class TelemetryCapture : IDisposable
{
    internal record Entry(EventId Id, LogLevel Level, ActivityTraceId TraceId, string? Message,
        Dictionary<string, object?> Fields, string? Exception);
    internal record Point(string Name, string? Unit, double Value, Dictionary<string, object?> Tags);
    internal record ExportedPoint(string Meter, string Name, string? Unit, long Value, double? HistogramSum,
        Dictionary<string, object?> Tags);

    private readonly MeterListener listener = new();
    internal ConcurrentQueue<Point> Points { get; } = new();
    internal ConcurrentQueue<Activity> Spans { get; } = new();
    internal ConcurrentQueue<Entry> Logs { get; } = new();
    private readonly MetricExporter exporter = new();
    private BaseExportingMetricReader? reader;

    internal TelemetryCapture()
    {
        listener.InstrumentPublished = (instrument, meterListener) =>
        {
            if (instrument.Meter.Name == "ImageBoard")
            {
                meterListener.EnableMeasurementEvents(instrument);
            }
        };
        listener.SetMeasurementEventCallback<long>((instrument, value, tags, _) =>
            Points.Enqueue(new(instrument.Name, instrument.Unit, value, new(tags.ToArray()))));
        listener.SetMeasurementEventCallback<double>((instrument, value, tags, _) =>
            Points.Enqueue(new(instrument.Name, instrument.Unit, value, new(tags.ToArray()))));
        listener.Start();
    }

    internal void Configure(IWebHostBuilder builder)
    {
        reader = new BaseExportingMetricReader(exporter);
        builder.ConfigureServices(services => services.AddOpenTelemetry()
            .WithMetrics(metrics => metrics.AddReader(reader))
            .WithTracing(tracing => tracing.AddProcessor(new CaptureProcessor<Activity>(Spans.Enqueue))));
        builder.ConfigureLogging(logging => logging.AddOpenTelemetry(options =>
            options.AddProcessor(new CaptureProcessor<LogRecord>(record =>
                Logs.Enqueue(new(record.EventId, record.LogLevel, record.TraceId, record.FormattedMessage ?? record.Body,
                    new(record.Attributes ?? []), record.Exception?.ToString()))))));
    }

    internal void Clear()
    {
        Points.Clear();
        Logs.Clear();
        Spans.Clear();
    }

    internal void AssertOperations(string name, params string[] expected)
    {
        var points = Points.Where(p => Equals(p.Tags.GetValueOrDefault("operation"), name)).ToArray();
        Assert.Equal(expected.Length * 2, points.Length);
        foreach (var instrument in new[] { "imageboard.operations", "imageboard.operation.duration" })
        {
            var samples = points.Where(p => p.Name == instrument);
            Assert.Equal(expected.Order(), samples.Select(p =>
            {
                var reason = p.Tags.GetValueOrDefault("reason");
                Assert.Equal(reason is null ? 2 : 3, p.Tags.Count);
                if (instrument == "imageboard.operations")
                {
                    Assert.Equal("{operation}", p.Unit);
                    Assert.Equal(1, p.Value);
                }
                else
                {
                    Assert.Equal("s", p.Unit);
                    Assert.InRange(p.Value, double.Epsilon, 120);
                }

                return p.Tags["outcome"] + (reason is null ? "" : "/" + reason);
            }).Order());
        }
    }

    internal void AssertNoLeaks(params string[] markers)
    {
        var data = string.Join('\n', Spans.SelectMany(span => new[]
        {
            span.DisplayName, span.TraceStateString, span.StatusDescription, string.Join(" ", span.TagObjects),
            string.Join(" ", span.Events.Select(e => e.Name + string.Join(" ", e.Tags)))
        }).Concat(Logs.Select(log => log.Message + log.Exception + string.Join(" ", log.Fields)))
          .Concat(Points.Select(p => p.Name + string.Join(" ", p.Tags))));
        foreach (var marker in markers)
        {
            Assert.DoesNotContain(marker, data, StringComparison.OrdinalIgnoreCase);
        }
    }

    public void Dispose() => listener.Dispose();

    internal ExportedPoint[] CollectDatabaseMetrics() =>
        CollectMetrics().Where(p => p.Meter is "Npgsql" or "ImageBoard.PostgreSQL").ToArray();

    internal ExportedPoint[] CollectApplicationMetrics() =>
        CollectMetrics().Where(p => p.Meter == "ImageBoard").ToArray();

    internal ExportedPoint[] CollectRuntimeMetrics() =>
        CollectMetrics().Where(p => p.Meter == "System.Runtime").ToArray();

    private List<ExportedPoint> CollectMetrics()
    {
        Assert.NotNull(reader);
        Assert.True(reader.Collect(5000));
        Assert.False(exporter.HasExemplars);
        return exporter.Exported;
    }

    // Проверяем результат после применения настроек SDK. MeterListener видит исходные измерения.
    private sealed class MetricExporter : BaseExporter<Metric>
    {
        internal List<ExportedPoint> Exported { get; } = [];
        internal bool HasExemplars { get; private set; }

        public override ExportResult Export(in Batch<Metric> batch)
        {
            Exported.Clear();
            HasExemplars = false;
            foreach (var metric in batch)
            {
                if (metric.MeterName is not ("Npgsql" or "ImageBoard.PostgreSQL" or "ImageBoard" or "System.Runtime"))
                {
                    continue;
                }

                foreach (ref readonly var point in metric.GetMetricPoints())
                {
                    HasExemplars |= point.TryGetExemplars(out _);
                    var tags = new Dictionary<string, object?>();
                    foreach (var tag in point.Tags)
                    {
                        tags.Add(tag.Key, tag.Value);
                    }

                    var value = metric.MetricType switch
                    {
                        MetricType.Histogram => point.GetHistogramCount(),
                        MetricType.LongSum or MetricType.LongSumNonMonotonic => point.GetSumLong(),
                        _ => 0
                    };
                    Exported.Add(new(metric.MeterName, metric.Name, metric.Unit, value,
                        metric.MetricType == MetricType.Histogram ? point.GetHistogramSum() : null, tags));
                }
            }
            return ExportResult.Success;
        }
    }

    private sealed class CaptureProcessor<T>(Action<T> collect) : BaseProcessor<T> where T : class
    {
        public override void OnEnd(T data) => collect(data);
    }
}
