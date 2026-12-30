using System.Net;
using System.Net.Http.Json;
using System.Text;
using System.Text.Json;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.AspNetCore.TestHost;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Diagnostics.HealthChecks;
using Microsoft.Extensions.Hosting;
using Xunit;

namespace ImageBoard.IntegrationTests;

public sealed class ApiBootstrapTests(WebApplicationFactory<Program> factory)
    : IClassFixture<WebApplicationFactory<Program>>
{
    [Theory]
    [InlineData("false", 2)]
    [InlineData("true", 0)]
    public void PreviewDoesNotStartApplicationWorkers(string preview, int expected)
    {
        using var api = factory.WithWebHostBuilder(builder => builder.UseSetting("Release:Preview", preview));
        var workers = api.Services.GetServices<IHostedService>()
            .Where(worker => worker.GetType().Namespace?.StartsWith("ImageBoard.Modules.", StringComparison.Ordinal) == true)
            .Select(worker => worker.GetType().Name)
            .Order()
            .ToArray();

        Assert.Equal(expected, workers.Length);
        if (expected > 0)
            Assert.Equal(new[] { "EngagementWorker", "VoteWorker" }, workers);
    }

    [Fact]
    public async Task TemporaryServingPairAcceptsApplicationMethodsWithoutStartingWorkers()
    {
        const string revision = "1234567890123456789012345678901234567890";
        using var api = factory.WithWebHostBuilder(builder => builder
            .UseSetting("Release:Preview", "true")
            .UseSetting("Release:Serving", "true")
            .UseSetting("Release:Revision", revision));
        using var client = api.CreateClient(new() { AllowAutoRedirect = false });
        using var write = await client.PostAsync("/missing-route", null);

        Assert.Equal(HttpStatusCode.NotFound, write.StatusCode);
        Assert.Equal(revision, Assert.Single(write.Headers.GetValues("X-ImageBoard-Revision")));
        Assert.DoesNotContain(api.Services.GetServices<IHostedService>(), worker =>
            worker.GetType().Namespace?.StartsWith("ImageBoard.Modules.", StringComparison.Ordinal) == true);
    }

    [Fact]
    public async Task PreviewRejectsWritesButExposesRevisionOnReads()
    {
        const string revision = "1234567890123456789012345678901234567890";
        using var api = factory.WithWebHostBuilder(builder => builder
            .UseSetting("Release:Preview", "true")
            .UseSetting("Release:Revision", revision));
        using var client = api.CreateClient(new() { AllowAutoRedirect = false });

        using var write = await client.PostAsync("/api/identity/accounts", null);
        using var live = await client.GetAsync("/health/live");

        Assert.Equal(HttpStatusCode.MethodNotAllowed, write.StatusCode);
        Assert.Equal(HttpStatusCode.OK, live.StatusCode);
        Assert.Equal(revision, Assert.Single(live.Headers.GetValues("X-ImageBoard-Preview")));
    }

    [Fact]
    public async Task AnonymousLivenessReturnsOnlyHealthy()
    {
        using var client = factory.CreateClient(new() { AllowAutoRedirect = false });

        using var response = await client.GetAsync("/health/live");

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.Equal("text/plain", response.Content.Headers.ContentType?.MediaType);
        Assert.Equal("Healthy", await response.Content.ReadAsStringAsync());
    }

    [Fact]
    public async Task ProductionLivenessSkipsDependencyChecks()
    {
        var calls = 0;
        using var production = factory.WithWebHostBuilder(builder =>
        {
            builder.UseEnvironment(Environments.Production);
            builder.ConfigureTestServices(services =>
                services.AddHealthChecks().AddCheck("dependency", () =>
                {
                    Interlocked.Increment(ref calls);
                    return HealthCheckResult.Unhealthy();
                }));
        });
        using var client = production.CreateClient(new() { AllowAutoRedirect = false });

        using var response = await client.GetAsync("/health/live");

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.Equal("Healthy", await response.Content.ReadAsStringAsync());
        Assert.Equal(0, calls);
    }

    [Fact]
    public async Task RegistrationWithoutDatabaseReturnsServiceUnavailable()
    {
        using var api = factory.WithWebHostBuilder(builder =>
            builder.UseSetting("ConnectionStrings:imageboard", string.Empty));
        using var client = api.CreateClient(new() { AllowAutoRedirect = false });
        using var response = await client.PostAsJsonAsync("/api/identity/accounts", new
        {
            username = "test_reader",
            password = "Sparrows over snow 27"
        });

        Assert.Equal(HttpStatusCode.ServiceUnavailable, response.StatusCode);
        var problem = await response.Content.ReadFromJsonAsync<ProblemDetails>();
        Assert.Equal(503, problem?.Status);
    }

    [Theory]
    [InlineData("{", "application/json", HttpStatusCode.BadRequest)]
    [InlineData("null", "application/json", HttpStatusCode.BadRequest)]
    [InlineData("{}", "text/plain", HttpStatusCode.UnsupportedMediaType)]
    public async Task RegistrationRejectsInvalidRequestBody(string body, string contentType, HttpStatusCode status)
    {
        using var api = factory.WithWebHostBuilder(builder => builder.UseEnvironment(Environments.Production));
        using var client = api.CreateClient(new() { AllowAutoRedirect = false });
        using var content = new StringContent(body, Encoding.UTF8, contentType);
        using var response = await client.PostAsync("/api/identity/accounts", content);

        Assert.Equal(status, response.StatusCode);
        Assert.Equal("application/problem+json", response.Content.Headers.ContentType?.MediaType);
        var problem = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal((int)status, problem.GetProperty("status").GetInt32());
        Assert.False(problem.TryGetProperty("errors", out _));
    }

    [Theory]
    [InlineData("/missing")]
    [InlineData("/health/live/unknown")]
    [InlineData("/health/ready/unknown")]
    public async Task UnknownPathReturnsNotFound(string path)
    {
        using var client = factory.CreateClient(new() { AllowAutoRedirect = false });

        using var response = await client.GetAsync(path);

        Assert.Equal(HttpStatusCode.NotFound, response.StatusCode);
        var problem = await response.Content.ReadFromJsonAsync<ProblemDetails>();
        Assert.Equal(404, problem?.Status);
    }
}
