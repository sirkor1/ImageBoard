var builder = DistributedApplication.CreateBuilder(args);

builder.AddDotnetProject("api", "../Api/ImageBoard.Api.csproj")
    .WithHttpHealthCheck("/health/live");

builder.Build().Run();
