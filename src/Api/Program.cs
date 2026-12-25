using ImageBoard.ServiceDefaults;
using Microsoft.Extensions.Diagnostics.HealthChecks;

var builder = WebApplication.CreateBuilder(args);
builder.AddServiceDefaults();
builder.Services.AddProblemDetails();

const string DatabaseName = "imageboard";
if (string.IsNullOrWhiteSpace(builder.Configuration.GetConnectionString(DatabaseName)))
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
app.MapDefaultEndpoints();

app.Run();

public partial class Program { }
