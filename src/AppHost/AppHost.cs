var builder = DistributedApplication.CreateBuilder(args);

var database = builder.AddPostgres("postgres")
    .WithImageTag("18")
    .AddDatabase("imageboard");

builder.AddDotnetProject("api", "../Api/ImageBoard.Api.csproj")
    .WithReference(database)
    .WithEnvironment("Identity__MigrateOnStartup", "true")
    .WaitFor(database)
    .WithHttpHealthCheck("/health/ready");

builder.Build().Run();
