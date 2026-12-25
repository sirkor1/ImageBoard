using System.Collections.Concurrent;
using System.Diagnostics;
using System.Reflection;
using ImageBoard.Modules.Communities;
using ImageBoard.Modules.Identity;
using ImageBoard.Modules.Users;
using ImageBoard.Observability;
using Microsoft.Extensions.DependencyInjection;
using Xunit;

namespace ImageBoard.IntegrationTests;

[Collection("Telemetry")]
public sealed class OperationObserverTests
{
    [Fact]
    public void EarlyExitAndRepeatedDisposeRecordBothMetricsOnceWithoutTracing()
    {
        using var services = new ServiceCollection().AddMetrics().AddSingleton<OperationObserver>().BuildServiceProvider();
        using var capture = new TelemetryCapture();
        var observer = services.GetRequiredService<OperationObserver>();
        var parent = Activity.Current;
        ExitEarly();
        using var operation = observer.Start("test.double");
        Assert.Same(parent, Activity.Current);
        operation.Success();
        Parallel.Invoke(operation.Dispose, operation.Dispose);
        capture.AssertOperations("test.double", "success");
        capture.AssertOperations("test.early", "incomplete");

        void ExitEarly()
        {
            using var early = observer.Start("test.early");
        }
    }

    [Fact]
    public async Task ParallelBranchesKeepTheirOwnResultAndOnlyExplicitFailureHasAnErrorType()
    {
        using var services = new ServiceCollection().AddMetrics().AddSingleton<OperationObserver>().BuildServiceProvider();
        var observer = services.GetRequiredService<OperationObserver>();
        using var capture = new TelemetryCapture();
        var stopped = new ConcurrentQueue<Activity>();
        using var listener = new ActivityListener
        {
            ShouldListenTo = source => source.Name == "ImageBoard",
            Sample = (ref ActivityCreationOptions<ActivityContext> _) => ActivitySamplingResult.AllDataAndRecorded,
            ActivityStopped = stopped.Enqueue
        };
        ActivitySource.AddActivityListener(listener);
        using var parent = new Activity("request").Start();
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var tasks = new[] { RunBranch("success"), RunBranch("cancelled"), RunBranch("incomplete"), RunBranch("failed") };
        release.SetResult();
        await Assert.ThrowsAsync<IOException>(() => Task.WhenAll(tasks));
        Assert.Same(parent, Activity.Current);
        capture.AssertOperations("test.parallel", "success", "cancelled", "incomplete", "failed");
        Assert.Equal(4, stopped.Count);
        Assert.All(stopped, span =>
        {
            Assert.Equal(parent.SpanId, span.ParentSpanId);
            var failed = Equals(span.GetTagItem("imageboard.outcome"), "failed");
            Assert.Equal(failed ? "System.TimeoutException" : null, span.GetTagItem("error.type"));
            Assert.Equal(failed ? ActivityStatusCode.Error : ActivityStatusCode.Unset, span.Status);
            Assert.Null(span.StatusDescription);
            Assert.Empty(span.Events);
        });

        async Task RunBranch(string result)
        {
            using var operation = observer.Start("test.parallel");
            await release.Task;
            switch (result)
            {
                case "success": operation.Success(); break;
                case "cancelled": operation.Cancelled(); break;
                case "failed": operation.Failure(new TimeoutException("private")); break;
                default: throw new IOException("private");
            }
        }
    }

    [Fact]
    public void EveryDeclaredTelemetryValueHasAStableExternalName()
    {
        var modules = new[] { typeof(IdentityModule), typeof(UsersModule), typeof(CommunitiesModule) };
        var names = modules.SelectMany(module => module.Assembly.GetTypes())
            .SelectMany(type => type.GetMethods(BindingFlags.Static | BindingFlags.NonPublic))
            .Where(method => method.Name == "TelemetryName")
            .SelectMany(method => Enum.GetValues(method.GetParameters().Single().ParameterType).Cast<object>()
                .Select(value => Assert.IsType<string>(method.Invoke(null, [value]))));
        string[] expected =
        [
            "identity.register", "identity.signin", "identity.signout", "username_taken", "rate_limited",
            "invalid_credentials", "users.profile.get", "users.profile.update", "not_found",
            "communities.create", "communities.get", "communities.membership_prepared", "name_taken", "not_found"
        ];
        Assert.Equal(expected.Order(), names.Order());
    }
}
