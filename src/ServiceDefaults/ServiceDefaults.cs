using ImageBoard.Observability;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Diagnostics.HealthChecks;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using OpenTelemetry;
using OpenTelemetry.Metrics;
using OpenTelemetry.Trace;

namespace ImageBoard.ServiceDefaults;

public static class ServiceDefaults
{
    private const string LivenessPath = "/health/live";
    private const string ReadinessPath = "/health/ready";

    public static void AddServiceDefaults(this IHostApplicationBuilder builder)
    {
        builder.Services.AddHealthChecks();
        builder.Services.AddSingleton<OperationObserver>();
        // Эти категории могут писать URL, SQL, значения параметров или исходные исключения.
        builder.Logging.AddFilter("Microsoft.AspNetCore", LogLevel.Warning);
        builder.Logging.AddFilter("Microsoft.AspNetCore.Hosting.Diagnostics", LogLevel.None);
        builder.Logging.AddFilter("Microsoft.AspNetCore.Diagnostics", LogLevel.None);
        builder.Logging.AddFilter("Microsoft.AspNetCore.Server.Kestrel", LogLevel.None);
        builder.Logging.AddFilter("Microsoft.EntityFrameworkCore", LogLevel.None);
        builder.Logging.AddFilter("Microsoft.Extensions.Diagnostics.HealthChecks", LogLevel.None);
        builder.Logging.AddFilter("Npgsql", LogLevel.None);
        builder.Logging.AddOpenTelemetry();

        var telemetry = builder.Services.AddOpenTelemetry()
            .WithMetrics(metrics => metrics
                .AddMeter(OperationObserver.SourceName, PostgresConnectionMetrics.MeterName)
                .AddInstrumentation(static () => new PostgresConnectionMetrics())
                // Exemplars могут вернуть отфильтрованные метки через Exemplar.FilteredTags.
                .SetExemplarFilter(ExemplarFilterType.AlwaysOff)
                // Драйвер измеряет все пулы процесса, включая созданные без явного имени.
                // Не экспортируем адрес сервера и имя пула, которое может содержать строку подключения.
                .AddView(instrument => instrument.Meter.Name != "Npgsql" ? null : instrument.Name switch
                {
                    PostgresConnectionMetrics.Count or PostgresConnectionMetrics.Max => MetricStreamConfiguration.Drop,
                    _ => new MetricStreamConfiguration { TagKeys = ["db.system.name"] }
                })
                .AddAspNetCoreInstrumentation())
            .WithTracing(tracing => tracing
                .AddSource(OperationObserver.SourceName, "Npgsql")
                .AddAspNetCoreInstrumentation(options =>
                {
                    options.RecordException = false;
                    options.Filter = context => context.Request.Path != LivenessPath
                        && context.Request.Path != ReadinessPath;
                })
                .AddProcessor(new SafeTraceProcessor()));

        if (!string.IsNullOrWhiteSpace(builder.Configuration["OTEL_EXPORTER_OTLP_ENDPOINT"]))
        {
            telemetry.UseOtlpExporter();
        }
    }

    public static void MapDefaultEndpoints(this WebApplication app)
    {
        app.MapHealthChecks(LivenessPath, new HealthCheckOptions
        {
            // Живость процесса не зависит от проверок готовности внешних систем.
            Predicate = _ => false
        }).AllowAnonymous();

        app.MapHealthChecks(ReadinessPath).AllowAnonymous();
    }
}
