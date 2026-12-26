using Aspire.Hosting.ApplicationModel;

var builder = DistributedApplication.CreateBuilder(args);

const string DatabaseName = "imageboard";
var postgres = builder.AddPostgres("postgres").WithImageTag("18");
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
