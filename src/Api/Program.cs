using ImageBoard.Modules.Communities;
using ImageBoard.Modules.Identity;
using ImageBoard.Modules.Users;
using ImageBoard.ServiceDefaults;
using Microsoft.Extensions.Diagnostics.HealthChecks;

var builder = WebApplication.CreateBuilder(args);
builder.AddServiceDefaults();
builder.Services.AddProblemDetails();
builder.Services.AddControllers().AddIdentityControllers()
    .AddApplicationPart(typeof(UsersModule).Assembly)
    .AddApplicationPart(typeof(CommunitiesModule).Assembly);

const string DatabaseName = "imageboard";
var connectionString = builder.Configuration.GetConnectionString(DatabaseName);
builder.Services.AddIdentityModule(connectionString);
builder.Services.AddIdentityAuthentication(builder.Environment.IsDevelopment());
builder.Services.AddUsersModule(connectionString);
builder.Services.AddCommunitiesModule(connectionString);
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
            source.ConnectionStringBuilder.Timeout = 1;
            source.ConnectionStringBuilder.CommandTimeout = 1;
        });
}

var app = builder.Build();
app.UseExceptionHandler();
app.UseStatusCodePages();
app.UseAuthentication();
app.UseAuthorization();
app.MapDefaultEndpoints();
app.MapControllers();

app.Run();

public partial class Program { }
