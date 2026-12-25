using ImageBoard.Modules.Identity.Features.RegisterAccount;
using ImageBoard.Modules.Identity.Persistence;
using Microsoft.AspNetCore.Identity;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.Controllers;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;

namespace ImageBoard.Modules.Identity;

public static class IdentityModule
{
    public static void AddIdentityModule(this IServiceCollection services, string? connectionString)
    {
        services.AddDbContext<IdentityDbContext>(options => options.UseNpgsql(
            connectionString,
            postgres => postgres.MigrationsHistoryTable("__EFMigrationsHistory", IdentityDbContext.Schema)));
        services.Configure<PasswordHasherOptions>(options => options.IterationCount = 220_000);
        services.AddScoped<IPasswordHasher<Account>, PasswordHasher<Account>>();
        services.AddScoped(provider => new AccountRegistration(
            provider.GetRequiredService<IdentityDbContext>(),
            provider.GetRequiredService<IPasswordHasher<Account>>()));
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

    public static async Task MigrateIdentityAsync(this IServiceProvider services, CancellationToken cancellationToken)
    {
        await using var scope = services.CreateAsyncScope();
        var database = scope.ServiceProvider.GetRequiredService<IdentityDbContext>();
        await database.Database.MigrateAsync(cancellationToken);
    }
}
