using ImageBoard.Modules.Identity;
using ImageBoard.ServiceDefaults;
using Microsoft.Extensions.Diagnostics.HealthChecks;

var builder = WebApplication.CreateBuilder(args);
builder.AddServiceDefaults();
builder.Services.AddProblemDetails();
builder.Services.AddControllers().AddIdentityControllers();

const string DatabaseName = "imageboard";
var connectionString = builder.Configuration.GetConnectionString(DatabaseName);
builder.Services.AddIdentityModule(connectionString);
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
if (app.Configuration.GetValue<bool>("Identity:MigrateOnStartup"))
{
    await app.Services.MigrateIdentityAsync(app.Lifetime.ApplicationStopping);
}

app.UseExceptionHandler();
app.UseStatusCodePages();
app.MapDefaultEndpoints();
app.MapControllers();

app.Run();

public partial class Program { }
