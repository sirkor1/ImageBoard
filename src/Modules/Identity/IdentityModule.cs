using ImageBoard.Modules.Identity.Contracts;
using ImageBoard.Modules.Identity.Features;
using ImageBoard.Modules.Identity.Features.RegisterAccount;
using ImageBoard.Modules.Identity.Features.Sessions;
using ImageBoard.Modules.Identity.Persistence;
using ImageBoard.Observability;
using Microsoft.AspNetCore.Authentication.Cookies;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Identity;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.Controllers;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Options;

namespace ImageBoard.Modules.Identity;

public static class IdentityModule
{
    public static void AddIdentityModule(this IServiceCollection services, string? connectionString)
    {
        services.AddDbContext<IdentityDbContext>(options => options.UseNpgsql(connectionString,
            string.IsNullOrWhiteSpace(connectionString) ? null :
                postgres => postgres.ConfigureDataSource(source => source.Name = "imageboard.modules")));
        services.Configure<PasswordHasherOptions>(options => options.IterationCount = 220_000);
        services.AddScoped<IPasswordHasher<Account>, PasswordHasher<Account>>();
        services.AddSingleton(provider => new UnknownAccount(
            new PasswordHasher<Account>(provider.GetRequiredService<IOptions<PasswordHasherOptions>>())));
        services.AddSingleton(TimeProvider.System);
        services.AddSingleton<SignInRateLimiter>();
        services.AddSingleton<SignInMetrics>();
        services.AddScoped<IAccountSessions, AccountSessions>();
        services.AddScoped<IAccountDirectory, AccountDirectory>();
        services.AddScoped<SessionCookieEvents>();
        services.AddScoped(provider => new AccountRegistration(
            provider.GetRequiredService<IdentityDbContext>(),
            provider.GetRequiredService<IPasswordHasher<Account>>(), provider.GetRequiredService<OperationObserver>(),
            provider.GetRequiredService<ILogger<AccountRegistration>>()));
    }

    public static void AddIdentityAuthentication(this IServiceCollection services, bool isDevelopment)
    {
        services.AddHttpContextAccessor();
        services.AddScoped<ICurrentUser, CurrentUser>();
        services.AddAuthentication(CookieAuthenticationDefaults.AuthenticationScheme).AddCookie(options =>
        {
            options.Cookie.Name = SessionCookieEvents.CookieName;
            options.Cookie.HttpOnly = true;
            options.Cookie.SameSite = SameSiteMode.Strict;
            options.Cookie.SecurePolicy = isDevelopment ? CookieSecurePolicy.SameAsRequest : CookieSecurePolicy.Always;
            options.Cookie.Path = "/";
            options.SlidingExpiration = false;
            options.EventsType = typeof(SessionCookieEvents);
        });
        services.AddAuthorization();
    }

    public static IMvcBuilder AddIdentityControllers(this IMvcBuilder mvc) => mvc
        .AddApplicationPart(typeof(IdentityModule).Assembly)
        .ConfigureApiBehaviorOptions(options =>
        {
            var defaultResponse = options.InvalidModelStateResponseFactory;
            // Ошибки разбора тела регистрации возвращаются как ProblemDetails.
            options.InvalidModelStateResponseFactory = context => context.ActionDescriptor is ControllerActionDescriptor action
                && action.ControllerTypeInfo.AsType() == typeof(AccountsController)
                ? new BadRequestResult()
                : defaultResponse(context);
        });
}
