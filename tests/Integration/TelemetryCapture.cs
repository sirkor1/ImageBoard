using System.Collections.Concurrent;
using System.Diagnostics;
using System.Diagnostics.Metrics;
using Microsoft.AspNetCore.Hosting;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;
using OpenTelemetry;
using OpenTelemetry.Logs;
using OpenTelemetry.Trace;
using Xunit;

namespace ImageBoard.IntegrationTests;

// Источники Activity и Meter видны всему процессу. В том числе другим фабрикам API.
[CollectionDefinition("Telemetry", DisableParallelization = true)]
public sealed class TelemetryCollection;

internal sealed class TelemetryCapture : IDisposable
{
    internal record Entry(EventId Id, LogLevel Level, ActivityTraceId TraceId, string? Message,
        Dictionary<string, object?> Fields, string? Exception);
    internal record Point(string Name, string? Unit, double Value, Dictionary<string, object?> Tags);

    private readonly MeterListener listener = new();
    internal ConcurrentQueue<Point> Points { get; } = new();
    internal ConcurrentQueue<Activity> Spans { get; } = new();
    internal ConcurrentQueue<Entry> Logs { get; } = new();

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
        builder.ConfigureServices(services => services.AddOpenTelemetry()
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
                    Assert.InRange(p.Value, 0, 120);
                }

                return p.Tags["outcome"] + (reason is null ? "" : "/" + reason);
            }).Order());
        }
    }

    internal void AssertNoLeaks(params string[] markers)
    {
        var data = string.Join('\n', Spans.SelectMany(span => new[]
        {
            span.DisplayName, span.StatusDescription, string.Join(" ", span.TagObjects),
            string.Join(" ", span.Events.Select(e => e.Name + string.Join(" ", e.Tags)))
        }).Concat(Logs.Select(log => log.Message + log.Exception + string.Join(" ", log.Fields)))
          .Concat(Points.Select(p => p.Name + string.Join(" ", p.Tags))));
        foreach (var marker in markers)
        {
            Assert.DoesNotContain(marker, data, StringComparison.OrdinalIgnoreCase);
        }
    }

    public void Dispose() => listener.Dispose();

    private sealed class CaptureProcessor<T>(Action<T> collect) : BaseProcessor<T> where T : class
    {
        public override void OnEnd(T data) => collect(data);
    }
}
