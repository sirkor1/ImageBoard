using System.Net;
using System.Net.Http.Json;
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
