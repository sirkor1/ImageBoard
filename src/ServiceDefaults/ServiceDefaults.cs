using ImageBoard.Observability;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Diagnostics.HealthChecks;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using OpenTelemetry;
using OpenTelemetry.Logs;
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
        builder.Services.PostConfigure<LoggerFilterOptions>(RestrictLogSources);
        builder.Logging.AddOpenTelemetry(options =>
        {
            options.IncludeScopes = false;
            options.IncludeFormattedMessage = true;
            options.AddProcessor(new EventAttributesProcessor());
        });

        var telemetry = builder.Services.AddOpenTelemetry()
            .WithMetrics(metrics => metrics
                .AddMeter(OperationObserver.SourceName, PostgresConnectionMetrics.MeterName)
                .AddMeter("System.Runtime")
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

    private static void RestrictLogSources(LoggerFilterOptions options)
    {
        // Автоматические записи и scopes могут содержать путь запроса, SQL и исходные исключения.
        // Ограничение действует и для консоли, даже при более точном правиле провайдера.
        options.CaptureScopes = false;
        options.Rules.Insert(0, new(null, null, null, null));
        for (var i = 0; i < options.Rules.Count; i++)
        {
            var rule = options.Rules[i];
            options.Rules[i] = new(rule.ProviderName, rule.CategoryName, rule.LogLevel, (provider, category, level) =>
                (category == "ImageBoard.Api.Middleware.RequestExceptionTelemetry"
                    || category?.StartsWith("ImageBoard.Modules.", StringComparison.Ordinal) == true)
                && (rule.Filter?.Invoke(provider, category, level) ?? true));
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
