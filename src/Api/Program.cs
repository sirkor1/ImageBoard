using ImageBoard.Api.Middleware;
using ImageBoard.Modules.Comments;
using ImageBoard.Modules.Communities;
using ImageBoard.Modules.Feed;
using ImageBoard.Modules.Identity;
using ImageBoard.Modules.Posts;
using ImageBoard.Modules.Users;
using ImageBoard.ServiceDefaults;
using Microsoft.Extensions.Diagnostics.HealthChecks;

var builder = WebApplication.CreateBuilder(args);
builder.AddServiceDefaults();
builder.Services.AddProblemDetails();
builder.Services.AddControllers().AddIdentityControllers()
    .AddApplicationPart(typeof(CommentsModule).Assembly)
    .AddApplicationPart(typeof(UsersModule).Assembly)
    .AddApplicationPart(typeof(PostsModule).Assembly)
    .AddApplicationPart(typeof(FeedModule).Assembly)
    .AddApplicationPart(typeof(CommunitiesModule).Assembly);

const string DatabaseName = "imageboard";
var connectionString = builder.Configuration.GetConnectionString(DatabaseName);
builder.Services.AddIdentityModule(connectionString);
builder.Services.AddIdentityAuthentication(builder.Environment.IsDevelopment());
builder.Services.AddUsersModule(connectionString);
builder.Services.AddCommunitiesModule(connectionString);
builder.Services.AddPostsModule(connectionString);
builder.Services.AddCommentsModule(connectionString);
builder.Services.AddFeedModule();
if (string.IsNullOrWhiteSpace(connectionString))
{
    builder.Services.AddHealthChecks().AddCheck(DatabaseName, () =>
        HealthCheckResult.Unhealthy("Не задана строка подключения к PostgreSQL."));
}
else
{
    // Источник используется только для проверки готовности.
    builder.AddNpgsqlDataSource(DatabaseName,
        configureSettings: settings => settings.DisableTracing = true,
        configureDataSourceBuilder: source =>
        {
            source.Name = "imageboard.readiness";
            source.ConnectionStringBuilder.Timeout = 1;
            source.ConnectionStringBuilder.CommandTimeout = 1;
            // Подписка на Npgsql общая для процесса. Пробы не должны порождать дочерние span.
            source.ConfigureTracing(tracing => tracing
                .EnablePhysicalOpenTracing(false)
                .ConfigureCommandFilter(_ => false)
                .ConfigureBatchFilter(_ => false));
        });
}

var app = builder.Build();
app.UseExceptionHandler(new ExceptionHandlerOptions { SuppressDiagnosticsCallback = _ => true });
app.UseMiddleware<RequestExceptionTelemetry>();
app.UseStatusCodePages();
app.UseAuthentication();
app.UseAuthorization();
app.MapDefaultEndpoints();
app.MapControllers();

app.Run();

public partial class Program { }
