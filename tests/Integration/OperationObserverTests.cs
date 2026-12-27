using System.Collections.Concurrent;
using System.Diagnostics;
using System.Diagnostics.Metrics;
using System.Reflection;
using ImageBoard.Modules.Comments;
using ImageBoard.Modules.Communities;
using ImageBoard.Modules.Feed;
using ImageBoard.Modules.Identity;
using ImageBoard.Modules.Posts;
using ImageBoard.Modules.Users;
using ImageBoard.Modules.Voting;
using ImageBoard.Modules.Moderation;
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
    public void FailingMeterFactoryDoesNotDisableOperationTracing()
    {
        var stopped = new ConcurrentQueue<Activity>();
        using var listener = new ActivityListener
        {
            ShouldListenTo = source => source.Name == "ImageBoard",
            Sample = (ref ActivityCreationOptions<ActivityContext> _) => ActivitySamplingResult.AllDataAndRecorded,
            ActivityStopped = stopped.Enqueue
        };
        ActivitySource.AddActivityListener(listener);
        using var meters = new FailingMeterFactory();
        using var observer = new OperationObserver(meters);
        using var parent = new Activity("request").Start();

        using (var operation = observer.Start("test.no_meter"))
        {
            operation.Success();
        }

        Assert.Equal(1, meters.Attempts);
        Assert.Same(parent, Activity.Current);
        var span = Assert.Single(stopped);
        Assert.Equal(parent.SpanId, span.ParentSpanId);
        Assert.Equal("success", span.GetTagItem("imageboard.outcome"));
    }

    [Fact]
    public async Task DurationInSecondsCoversTheWorkInsideTheScope()
    {
        using var services = new ServiceCollection().AddMetrics().AddSingleton<OperationObserver>().BuildServiceProvider();
        using var capture = new TelemetryCapture();
        var observer = services.GetRequiredService<OperationObserver>();

        var before = Stopwatch.GetTimestamp();
        TimeSpan work;
        using (var operation = observer.Start("test.duration"))
        {
            var inside = Stopwatch.GetTimestamp();
            await Task.Yield();
            work = Stopwatch.GetElapsedTime(inside);
            operation.Success();
        }

        var total = Stopwatch.GetElapsedTime(before);
        var duration = Assert.Single(capture.Points, p => p.Name == "imageboard.operation.duration");
        Assert.True(work > TimeSpan.Zero);
        Assert.InRange(duration.Value, work.TotalSeconds, total.TotalSeconds);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void FailingTraceCallbackPreservesParentAndOriginalException(bool failOnStart)
    {
        using var services = new ServiceCollection().AddMetrics().AddSingleton<OperationObserver>().BuildServiceProvider();
        using var capture = new TelemetryCapture();
        var observer = services.GetRequiredService<OperationObserver>();
        var calls = 0;
        void Fail(Activity _)
        {
            calls++;
            throw new InvalidOperationException("Trace listener failed");
        }

        using var listener = new ActivityListener
        {
            ShouldListenTo = source => source.Name == "ImageBoard",
            Sample = (ref ActivityCreationOptions<ActivityContext> _) => ActivitySamplingResult.AllDataAndRecorded,
            ActivityStarted = failOnStart ? Fail : null,
            ActivityStopped = failOnStart ? null : Fail
        };
        ActivitySource.AddActivityListener(listener);
        using var parent = new Activity("request").Start();
        var original = new IOException("Save failed");

        void Save()
        {
            using var operation = observer.Start("test.trace");
            throw original;
        }

        Assert.Same(original, Record.Exception(Save));
        Assert.Same(parent, Activity.Current);
        Assert.Equal(1, calls);
        capture.AssertOperations("test.trace", "incomplete");
    }

    [Theory]
    [InlineData("imageboard.operations", "imageboard.operation.duration")]
    [InlineData("imageboard.operation.duration", "imageboard.operations")]
    public void FailingMetricListenerDoesNotBreakSuccessOrOtherMeasurement(string failing, string healthy)
    {
        using var services = new ServiceCollection().AddMetrics().AddSingleton<OperationObserver>().BuildServiceProvider();
        using var capture = new TelemetryCapture();
        var observer = services.GetRequiredService<OperationObserver>();
        using var listener = new FailingMetricListener(failing);

        var operation = observer.Start("test.metric");
        operation.Success();
        operation.Dispose();
        operation.Dispose();
        Assert.Equal(1, listener.Calls);
        Assert.Equal("success", Assert.Single(capture.Points, p => p.Name == healthy).Tags["outcome"]);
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
        var modules = new[] { typeof(IdentityModule), typeof(UsersModule), typeof(CommunitiesModule),
            typeof(PostsModule), typeof(FeedModule), typeof(CommentsModule), typeof(VotingModule), typeof(ModerationModule) };
        var names = modules.SelectMany(module => module.Assembly.GetTypes())
            .SelectMany(type => type.GetMethods(BindingFlags.Static | BindingFlags.NonPublic))
            .Where(method => method.Name == "TelemetryName")
            .SelectMany(method => Enum.GetValues(method.GetParameters().Single().ParameterType).Cast<object>()
                .Select(value => (Key: $"{value.GetType().Name}.{value}", Name: method.Invoke(null, [value]))))
            .ToDictionary(pair => pair.Key, pair => Assert.IsType<string>(pair.Name));
        var expected = new Dictionary<string, string>
        {
            ["IdentityOperation.Exists"] = "identity.exists",
            ["ProfileOperation.Exists"] = "users.profile.exists",
            ["CommunityOperation.Exists"] = "communities.exists",
            ["PostOperation.CanRead"] = "posts.can_read",
            ["PostOperation.FilterReadable"] = "posts.filter_readable",
            ["CommentOperation.FilterActive"] = "comments.filter_active",
            ["VoteOperation.Enqueue"] = "voting.enqueue",
            ["VoteOperation.Batch"] = "voting.batch",
            ["VoteRejection.QueueFull"] = "queue_full",
            ["VoteOperation.Summary"] = "voting.summary",
            ["VoteRejection.NotFound"] = "not_found",
            ["VoteRejection.AccountChanged"] = "account_changed",
            ["IdentityOperation.Register"] = "identity.register",
            ["IdentityOperation.SignIn"] = "identity.signin",
            ["IdentityOperation.SignOut"] = "identity.signout",
            ["IdentityOperation.Username"] = "identity.username",
            ["IdentityRejection.NotFound"] = "not_found",
            ["IdentityOperation.Usernames"] = "identity.usernames",
            ["IdentityRejection.UsernameTaken"] = "username_taken",
            ["IdentityRejection.RateLimited"] = "rate_limited",
            ["IdentityRejection.InvalidCredentials"] = "invalid_credentials",
            ["ProfileOperation.Get"] = "users.profile.get",
            ["ProfileOperation.DisplayNames"] = "users.profile.display_names",
            ["ProfileOperation.Update"] = "users.profile.update",
            ["ProfileRejection.NotFound"] = "not_found",
            ["CommunityOperation.Create"] = "communities.create",
            ["CommunityOperation.Get"] = "communities.get",
            ["CommunityOperation.GetSummary"] = "communities.summary",
            ["CommunityOperation.GetSummaries"] = "communities.summaries",
            ["CommunityOperation.ListPublishable"] = "communities.publishable",
            ["PostOperation.Create"] = "posts.create",
            ["PostOperation.Get"] = "posts.get",
            ["PostOperation.ListAuthor"] = "posts.author",
            ["PostOperation.ListCommunity"] = "posts.community",
            ["PostOperation.Latest"] = "posts.latest",
            ["FeedOperation.ByTag"] = "feed.by_tag",
            ["FeedRejection.InvalidTag"] = "invalid_tag",
            ["FeedOperation.Fresh"] = "feed.fresh",
            ["FeedOperation.Hot"] = "feed.hot",
            ["FeedRejection.SnapshotExpired"] = "snapshot_expired",
            ["PostOperation.Candidates"] = "posts.candidates",
            ["PostOperation.Previews"] = "posts.previews",
            ["VoteOperation.PostScores"] = "voting.post_scores",
            ["CommentOperation.Create"] = "comments.create",
            ["CommentOperation.ActivePost"] = "comments.active_post",
            ["ReportOperation.Submit"] = "moderation.submit",
            ["ReportOperation.Queue"] = "moderation.queue",
            ["ReportOperation.Access"] = "moderation.access",
            ["CommunityOperation.ModerationScope"] = "communities.moderation_scope",
            ["PostOperation.ModerationScope"] = "posts.moderation_scope",
            ["PostOperation.Hide"] = "posts.hide",
            ["ReportOperation.Decide"] = "moderation.decide",
            ["ReportOperation.Decision"] = "moderation.decision",
            ["ReportRejection.DecisionConflict"] = "decision_conflict",
            ["ReportRejection.InvalidInput"] = "invalid_input",
            ["ReportRejection.AccountChanged"] = "account_changed",
            ["ReportRejection.NotFound"] = "not_found",
            ["ReportRejection.Forbidden"] = "forbidden",
            ["ReportRejection.InvalidCursor"] = "invalid_cursor",
            ["CommentOperation.Get"] = "comments.get",
            ["CommentOperation.List"] = "comments.list",
            ["CommentOperation.Context"] = "comments.context",
            ["CommentOperation.Page"] = "comments.page",
            ["CommentOperation.Delete"] = "comments.delete",
            ["CommentOperation.Moderate"] = "comments.moderate",
            ["CommentRejection.InvalidLimit"] = "invalid_limit",
            ["CommentRejection.InvalidCursor"] = "invalid_cursor",
            ["CommentRejection.DepthLimit"] = "depth_limit",
            ["CommentRejection.NotFound"] = "not_found",
            ["CommentRejection.AccountChanged"] = "account_changed",
            ["CommentRejection.PostUnavailable"] = "post_unavailable",
            ["CommentRejection.ParentNotFound"] = "parent_not_found",
            ["FeedRejection.InvalidCursor"] = "invalid_cursor",
            ["FeedRejection.InvalidLimit"] = "invalid_limit",
            ["PostRejection.InvalidTags"] = "invalid_tags",
            ["PostRejection.AccountChanged"] = "account_changed",
            ["CommunityRejection.AccountChanged"] = "account_changed",
            ["PostRejection.PublishingDenied"] = "publishing_denied",
            ["PostRejection.NotFound"] = "not_found",
            ["CommunityOperation.GetMembership"] = "communities.membership.get",
            ["CommunityOperation.Join"] = "communities.join",
            ["CommunityOperation.Leave"] = "communities.leave",
            ["CommunityOperation.CanPublish"] = "communities.can_publish",
            ["CommunityEvent.MembershipPrepared"] = "communities.membership_prepared",
            ["CommunityRejection.NameTaken"] = "name_taken",
            ["CommunityRejection.NotFound"] = "not_found",
            ["CommunityRejection.NotMember"] = "not_member",
            ["CommunityRejection.OwnerCannotLeave"] = "owner_cannot_leave"
        };
        Assert.Equal(expected.OrderBy(p => p.Key), names.OrderBy(p => p.Key));
    }

    private sealed class FailingMeterFactory : IMeterFactory
    {
        public int Attempts { get; private set; }

        public Meter Create(MeterOptions options)
        {
            Attempts++;
            throw new InvalidOperationException("Meter unavailable");
        }

        public void Dispose() { }
    }
}
