using Aspire.Hosting.ApplicationModel;

var builder = DistributedApplication.CreateBuilder(args);

const string DatabaseName = "imageboard";
// Даже локальный сервер может вывести значения параметров и текст ошибочного SQL в Aspire.
var postgres = builder.AddPostgres("postgres").WithImageTag("18")
    .WithArgs("-c", "log_statement=none", "-c", "log_min_error_statement=panic",
        "-c", "log_min_messages=panic", "-c", "log_parameter_max_length_on_error=0");
var database = postgres.AddDatabase(DatabaseName);
var endpoint = postgres.Resource.PrimaryEndpoint;
var apiPassword = builder.AddParameter("imageboard-api-password",
    new GenerateParameterDefault { MinLength = 32 }, secret: true);

var migrator = builder.AddExecutable("migrator", "go", "../../database/migrator", "run", ".")
    .WithEnvironment("PGHOST", endpoint.Property(EndpointProperty.Host))
    .WithEnvironment("PGPORT", endpoint.Property(EndpointProperty.Port))
    .WithEnvironment("PGDATABASE", DatabaseName)
    .WithEnvironment("PGUSER", "postgres")
    .WithEnvironment("PGPASSWORD", postgres.Resource.PasswordParameter)
    .WithEnvironment("PGSSLMODE", "disable")
    .WithEnvironment("IMAGEBOARD_LOCAL_API_PASSWORD", apiPassword)
    .WaitFor(database);

var apiConnection = ReferenceExpression.Create(
    $"Host={endpoint.Property(EndpointProperty.Host)};Port={endpoint.Property(EndpointProperty.Port)};Database={DatabaseName};Username=imageboard_api");

var api = builder.AddDotnetProject("api", "../Api/ImageBoard.Api.csproj")
    .WithEnvironment("ConnectionStrings__imageboard", apiConnection)
    .WithEnvironment("PGPASSWORD", apiPassword)
    .WaitForCompletion(migrator)
    .WithHttpHealthCheck("/health/ready");

if (builder.ExecutionContext.IsRunMode)
{
    builder.AddNextJsApp("web", "../../frontend/web")
        .WithEnvironment("IMAGEBOARD_API_URL", api.GetEndpoint("http"))
        .WaitFor(api);
}

builder.Build().Run();
