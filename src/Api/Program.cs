using ImageBoard.Api.Middleware;
using ImageBoard.Modules.Comments;
using ImageBoard.Modules.Communities;
using ImageBoard.Modules.Feed;
using ImageBoard.Modules.Identity;
using ImageBoard.Modules.Moderation;
using ImageBoard.Modules.Posts;
using ImageBoard.Modules.Posts.Contracts;
using ImageBoard.Modules.ReadingHistory;
using ImageBoard.Modules.Users.Contracts;
using ImageBoard.Modules.Users;
using ImageBoard.Modules.Voting;
using ImageBoard.ServiceDefaults;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Diagnostics.HealthChecks;
using Npgsql;

if (args is ["--release-capacity"])
{
    Environment.ExitCode = await ReleaseCapacity.ReportAsync();
    return;
}

var builder = WebApplication.CreateBuilder(args);
var preview = builder.Configuration.GetValue<bool>("Release:Preview");
builder.AddServiceDefaults();
builder.Services.AddProblemDetails();
builder.Services.AddControllers().AddIdentityControllers()
    .AddApplicationPart(typeof(CommentsModule).Assembly)
    .AddApplicationPart(typeof(VotingModule).Assembly)
    .AddApplicationPart(typeof(ModerationModule).Assembly)
    .AddApplicationPart(typeof(UsersModule).Assembly)
    .AddApplicationPart(typeof(PostsModule).Assembly)
    .AddApplicationPart(typeof(ReadingHistoryModule).Assembly)
    .AddApplicationPart(typeof(FeedModule).Assembly)
    .AddApplicationPart(typeof(CommunitiesModule).Assembly);

const string DatabaseName = "imageboard";
var connectionString = builder.Configuration.GetConnectionString(DatabaseName);
builder.Services.AddIdentityModule(ConfigureDatabase);
builder.Services.AddIdentityAuthentication(builder.Environment.IsDevelopment());
builder.Services.AddSingleton<NormalizeTag>(TagKey.Normalize);
builder.Services.AddUsersModule(ConfigureDatabase);
builder.Services.AddCommunitiesModule(ConfigureDatabase);
builder.Services.AddPostsModule(ConfigureDatabase);
builder.Services.AddReadingHistoryModule(ConfigureDatabase, startWorker: !preview);
builder.Services.AddCommentsModule(ConfigureDatabase);
builder.Services.AddVotingModule(ConfigureDatabase, startWorker: !preview);
builder.Services.AddModerationModule(ConfigureDatabase);
builder.Services.AddFeedModule();
if (string.IsNullOrWhiteSpace(connectionString))
{
    builder.Services.AddHealthChecks().AddCheck(DatabaseName, () =>
        HealthCheckResult.Unhealthy("Не задана строка подключения к PostgreSQL."));
}
else
{
    builder.AddNpgsqlDataSource(DatabaseName,
        configureSettings: settings =>
        {
            settings.DisableTracing = true;
            settings.DisableHealthChecks = true;
        },
        configureDataSourceBuilder: source =>
        {
            source.Name = "imageboard";
            // Трассировка Npgsql подключена в ServiceDefaults. Исключаем пробу готовности.
            source.ConfigureTracing(tracing => tracing
                .EnablePhysicalOpenTracing(false)
                .ConfigureCommandFilter(command => command.CommandText != PostgresReadiness.Query));
        });
    builder.Services.AddHealthChecks().AddCheck<PostgresReadiness>(DatabaseName);
}

var app = builder.Build();
var releaseRevision = app.Configuration["Release:Revision"];
if (preview || !string.IsNullOrEmpty(releaseRevision))
{
    var readOnly = preview && !app.Configuration.GetValue<bool>("Release:Serving");
    app.Use((context, next) =>
    {
        if (readOnly && !HttpMethods.IsGet(context.Request.Method) && !HttpMethods.IsHead(context.Request.Method))
        {
            context.Response.StatusCode = StatusCodes.Status405MethodNotAllowed;
            return Task.CompletedTask;
        }

        context.Response.Headers["X-ImageBoard-Revision"] = releaseRevision;
        if (preview)
        {
            context.Response.Headers["X-ImageBoard-Preview"] = releaseRevision;
        }

        return next(context);
    });
}
app.UseExceptionHandler(new ExceptionHandlerOptions { SuppressDiagnosticsCallback = _ => true });
app.UseMiddleware<RequestExceptionTelemetry>();
// Авторизация и разбор тела могут завершить запрос до выполнения фильтров MVC.
app.Use((context, next) =>
{
    if (context.Request.Path.StartsWithSegments("/api/reading-history") ||
        context.Request.Path.StartsWithSegments("/api/moderation") ||
        context.Request.Path.StartsWithSegments("/api/me/ignored-tags"))
    {
        context.Response.OnStarting(() =>
        {
            context.Response.Headers.CacheControl = "no-store";
            return Task.CompletedTask;
        });
    }

    return next(context);
});
app.UseStatusCodePages();
app.UseAuthentication();
app.UseAuthorization();
app.MapDefaultEndpoints();
app.MapControllers();

app.Run();

static void ConfigureDatabase(IServiceProvider services, DbContextOptionsBuilder options)
{
    if (services.GetService<NpgsqlDataSource>() is { } source)
        options.UseNpgsql(source);
    else
        options.UseNpgsql();
}

public partial class Program { }
