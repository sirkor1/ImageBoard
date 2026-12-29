using System.Diagnostics;
using System.Diagnostics.Metrics;
using System.Net;
using System.Net.Http.Json;
using ImageBoard.Observability;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
public sealed class RequestTelemetryTests : IDisposable
{
    private readonly TelemetryCapture capture = new();
    private readonly WebApplicationFactory<Program> api;
    private readonly HttpClient client;

    public RequestTelemetryTests()
    {
        api = new WebApplicationFactory<Program>().WithWebHostBuilder(builder =>
        {
            builder.UseEnvironment(Environments.Production);
            builder.UseSetting("ConnectionStrings:imageboard", "");
            builder.ConfigureServices(services =>
                services.AddControllers().AddApplicationPart(typeof(TelemetryTestController).Assembly));
            capture.Configure(builder);
        });
        client = api.CreateClient();
    }

    [Fact]
    public async Task ExportsRuntimeMetricsWithoutExceptionMessages()
    {
        using var response = await client.GetAsync("/telemetry-test/serialize?PrivateMarker=value");
        Assert.Equal(HttpStatusCode.InternalServerError, response.StatusCode);

        var points = capture.CollectRuntimeMetrics();
        var memory = Assert.Single(points, p => p.Name == "dotnet.process.memory.working_set");
        Assert.Equal("By", memory.Unit);
        Assert.True(memory.Value > 0);
        Assert.Contains(points, p => p.Name == "dotnet.process.cpu.time" && p.Unit == "s");
        Assert.Contains(points, p => p.Name == "dotnet.gc.collections" && p.Tags.ContainsKey("gc.heap.generation"));
        Assert.Contains(points, p => p.Name == "dotnet.thread_pool.thread.count");
        Assert.Contains(points, p => p.Name == "dotnet.jit.compiled_methods");
        Assert.Contains(points, p => p.Name == "dotnet.exceptions"
            && Equals(p.Tags.GetValueOrDefault("error.type"), nameof(InvalidOperationException)));
        Assert.All(points, p => Assert.DoesNotContain("PrivateMarker", string.Join(" ", p.Tags)));
    }

    [Fact]
    public void AutomaticDiagnosticsAreBlockedBeforeAnyProviderReceivesTheRecord()
    {
        var factory = api.Services.GetRequiredService<ILoggerFactory>();
        foreach (var category in new[] { "Microsoft.AspNetCore.Mvc.ModelBinding", "Microsoft.EntityFrameworkCore",
            "Npgsql.Command", "System.Net.Http.HttpClient", "ThirdParty" })
        {
            var logger = factory.CreateLogger(category);
            Assert.False(logger.IsEnabled(LogLevel.Warning));
            logger.LogWarning(new EventId(700), new Exception("PrivateMarker"), "SQL {Text}", "PrivateMarker");
        }

        capture.AssertNoLeaks("PrivateMarker");
    }

    [Fact]
    public async Task FailingSourceRegistrationPreservesFirstRequestAndBothMetrics()
    {
        var calls = 0;
        var listening = false;
        using var listener = new ActivityListener
        {
            ShouldListenTo = source =>
            {
                if (!listening || source.Name != "ImageBoard")
                {
                    return false;
                }

                calls++;
                throw new InvalidOperationException("Source registration failed");
            }
        };
        ActivitySource.AddActivityListener(listener);
        // При подключении слушатель обходит в том числе источники прежних фабрик.
        listening = true;

        using var response = await client.PostAsJsonAsync("/api/identity/accounts", new
        {
            username = "PrivateMarker", password = "PrivateMarker password"
        });

        Assert.Equal(HttpStatusCode.ServiceUnavailable, response.StatusCode);
        Assert.Equal(1, calls);
        capture.AssertOperations("identity.register", "failed");
        Assert.Single(capture.Logs, log => log.Id.Id == 3006);
        Assert.DoesNotContain(capture.Logs, log => log.Level >= LogLevel.Error);
    }

    [Theory]
    [InlineData("imageboard.operations", "imageboard.operation.duration")]
    [InlineData("imageboard.operation.duration", "imageboard.operations")]
    [InlineData("imageboard.identity.signin.retry_after", "imageboard.operations")]
    public async Task FailingInstrumentRegistrationPreservesFirstRequestAndOtherSignals(string failing, string healthy)
    {
        var calls = 0;
        using var listener = new MeterListener
        {
            InstrumentPublished = (instrument, _) =>
            {
                if (instrument.Meter.Name == "ImageBoard" && instrument.Name == failing)
                {
                    calls++;
                    throw new InvalidOperationException("Instrument registration failed");
                }
            }
        };
        listener.Start();

        using var response = await client.PostAsJsonAsync("/api/identity/accounts", new
        {
            username = "PrivateMarker", password = "PrivateMarker password"
        });

        Assert.Equal(HttpStatusCode.ServiceUnavailable, response.StatusCode);
        Assert.Equal(1, calls);
        Assert.Equal("failed", Assert.Single(capture.Points, p => p.Name == healthy).Tags["outcome"]);
        Assert.Single(capture.Spans, span => span.DisplayName == "identity.register");
        Assert.DoesNotContain(capture.Logs, log => log.Level >= LogLevel.Error);
    }

    [Fact]
    public async Task AbortedRequestDoesNotCountAsAServerError()
    {
        using var response = await client.GetAsync("/telemetry-test/abort");
        Assert.Equal(499, (int)response.StatusCode);
        capture.AssertOperations("test.abort", "incomplete");
        var http = await ServerSpanAsync("test.abort");
        Assert.NotEqual(ActivityStatusCode.Error, http.Status);
        Assert.Null(http.GetTagItem("error.type"));
        Assert.Empty(http.Events);
        Assert.DoesNotContain(capture.Logs, log => log.Level >= LogLevel.Error);
        capture.AssertNoLeaks("PrivateMarker");
    }

    [Fact]
    public async Task FailureAfterResponseStartsIsRecordedOnceWithoutReplacingTheResponse()
    {
        using var request = new HttpRequestMessage(HttpMethod.Get, "/telemetry-test/started");
        using var response = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead);
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        await Assert.ThrowsAsync<HttpRequestException>(() => response.Content.ReadAsStringAsync());
        var log = Assert.Single(capture.Logs, l => l.Level == LogLevel.Error);
        Assert.Equal("RequestFailed", log.Id.Name);
        Assert.Equal("System.InvalidOperationException", log.Fields["ExceptionType"]);
        capture.AssertNoLeaks("PrivateMarker");
    }

    [Fact]
    public async Task SerializationFailureLeavesCompletedOperationIntactAndRedactsAutomaticSignals()
    {
        client.DefaultRequestHeaders.Add("Cookie", "test=PrivateMarker");
        client.DefaultRequestHeaders.Add("User-Agent", "PrivateMarker");
        using var response = await client.GetAsync("/telemetry-test/serialize?PrivateMarker=value");
        Assert.Equal(HttpStatusCode.InternalServerError, response.StatusCode);
        var problem = await response.Content.ReadFromJsonAsync<ProblemDetails>();
        Assert.Equal(500, problem?.Status);
        capture.AssertOperations("test.save", "success");
        var saved = Assert.Single(capture.Spans, span => span.DisplayName == "test.save");
        Assert.Null(saved.GetTagItem("error.type"));
        var error = Assert.Single(capture.Logs, log => log.Level == LogLevel.Error);
        Assert.Equal(saved.TraceId, error.TraceId);
        Assert.Equal("System.InvalidOperationException", error.Fields["ExceptionType"]);
        Assert.Equal("RequestFailed", error.Fields["event.name"]);
        Assert.Equal(4001, error.Fields["event.id"]);
        Assert.Contains("System.InvalidOperationException", error.Message);
        capture.AssertNoLeaks("PrivateMarker", "exception.message", ".cs:");
    }

    [Fact]
    public async Task FailingLogProviderPreservesServiceResponseAndOriginalErrorType()
    {
        var provider = new FailingLogProvider();
        api.Services.GetRequiredService<ILoggerFactory>().AddProvider(provider);

        using var unavailable = await client.PostAsJsonAsync("/api/identity/accounts", new
        {
            username = "PrivateMarker", password = "PrivateMarker password"
        });
        Assert.Equal(HttpStatusCode.ServiceUnavailable, unavailable.StatusCode);
        capture.AssertOperations("identity.register", "failed");
        capture.Clear();

        using var failed = await client.GetAsync("/telemetry-test/serialize");
        Assert.Equal(HttpStatusCode.InternalServerError, failed.StatusCode);
        var http = await ServerSpanAsync("test.save");
        Assert.Equal("System.InvalidOperationException", http.GetTagItem("error.type"));
        Assert.Equal([3006, 4001], provider.Attempts);
    }

    [Fact]
    public async Task MissingConfigurationIsAnExplicitFailureAndHealthProbesAreNotTraced()
    {
        using var live = await client.GetAsync("/health/live");
        using var ready = await client.GetAsync("/health/ready");
        Assert.Equal(HttpStatusCode.OK, live.StatusCode);
        Assert.Equal(HttpStatusCode.ServiceUnavailable, ready.StatusCode);
        Assert.Empty(capture.Spans);
        using var response = await client.PostAsJsonAsync("/api/identity/accounts", new
        {
            username = "PrivateMarker", password = "PrivateMarker password"
        });
        Assert.Equal(HttpStatusCode.ServiceUnavailable, response.StatusCode);
        capture.AssertOperations("identity.register", "failed");
        var unavailable = Assert.Single(capture.Logs, log => log.Id.Id == 3006);
        Assert.Equal(("RegistrationUnavailable", LogLevel.Warning), (unavailable.Id.Name, unavailable.Level));
        capture.AssertNoLeaks("PrivateMarker");
    }

    // TestServer может отдать тело ответа до вызова OnEnd для серверного интервала.
    private async Task<Activity> ServerSpanAsync(string operation)
    {
        var traceId = Assert.Single(capture.Spans, span => span.DisplayName == operation).TraceId;
        bool Matches(Activity span) => span.Kind == ActivityKind.Server && span.TraceId == traceId;
        var timer = Stopwatch.StartNew();
        while (!capture.Spans.Any(Matches) && timer.Elapsed < TimeSpan.FromSeconds(5))
            await Task.Delay(10);
        return Assert.Single(capture.Spans, span => Matches(span));
    }

    public void Dispose()
    {
        client.Dispose();
        api.Dispose();
        capture.Dispose();
    }

    private sealed class FailingLogProvider : ILoggerProvider, ILogger
    {
        internal List<int> Attempts { get; } = [];
        public ILogger CreateLogger(string categoryName) => this;
        public bool IsEnabled(LogLevel logLevel) => true;
        public IDisposable? BeginScope<TState>(TState state) where TState : notnull => null;
        public void Dispose() { }

        public void Log<TState>(LogLevel logLevel, EventId eventId, TState state, Exception? exception,
            Func<TState, Exception?, string> formatter)
        {
            if (eventId.Id is 3006 or 4001)
            {
                Attempts.Add(eventId.Id);
                throw new IOException("Log provider failed");
            }
        }
    }
}

[ApiController]
[Route("telemetry-test")]
public sealed class TelemetryTestController(OperationObserver observer) : ControllerBase
{
    [HttpGet("abort")]
    public IActionResult AbortRequest()
    {
        using var operation = observer.Start("test.abort");
        HttpContext.RequestAborted = new CancellationToken(canceled: true);
        throw new OperationCanceledException("PrivateMarker", HttpContext.RequestAborted);
    }

    [HttpGet("serialize")]
    public IActionResult Serialize()
    {
        using var operation = observer.Start("test.save");
        operation.Success();
        return Ok(new BrokenResponse());
    }

    [HttpGet("started")]
    public async Task StartedAsync()
    {
        await Response.StartAsync();
        await Response.Body.FlushAsync();
        throw new InvalidOperationException("PrivateMarker");
    }

    private sealed class BrokenResponse
    {
        public string Value => throw new InvalidOperationException("PrivateMarker");
    }
}
