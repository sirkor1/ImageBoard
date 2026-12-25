using System.Text;
using System.Text.RegularExpressions;
using ImageBoard.Modules.Identity.Persistence;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Http.HttpResults;
using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;
using Npgsql;

namespace ImageBoard.Modules.Identity.Features.RegisterAccount;

internal static class RegisterAccountEndpoint
{
    private static readonly Regex UsernamePattern = new(@"\A[A-Za-z0-9_]{3,32}\z", RegexOptions.NonBacktracking);

    public static void Map(WebApplication app)
    {
        app.MapPost("/api/identity/accounts", RegisterAsync)
            .WithName("RegisterAccount")
            .WithSummary("Зарегистрировать учётную запись")
            .ProducesProblem(StatusCodes.Status409Conflict)
            .ProducesProblem(StatusCodes.Status503ServiceUnavailable)
            .AllowAnonymous();
    }

    private static async Task<Results<Created<RegisterAccountResponse>, ValidationProblem, ProblemHttpResult>> RegisterAsync(
        RegisterAccountRequest request,
        IdentityDbContext database,
        IPasswordHasher<Account> passwordHasher,
        CancellationToken cancellationToken)
    {
        var username = request.Username;
        var password = request.Password;
        var errors = new Dictionary<string, string[]>();
        if (username is null || !UsernamePattern.IsMatch(username))
        {
            errors.Add("username", ["Используйте от 3 до 32 латинских букв, цифр или знаков подчёркивания."]);
        }

        if (password is null || password.Length > 256 || string.IsNullOrWhiteSpace(password)
            || password.EnumerateRunes().Count() is < 15 or > 128)
        {
            errors.Add("password", ["Введите от 15 до 128 символов, включая хотя бы один непробельный."]);
        }

        if (errors.Count != 0)
        {
            return TypedResults.ValidationProblem(errors, title: "Проверьте данные регистрации.");
        }

        if (string.IsNullOrWhiteSpace(database.Database.GetConnectionString()))
        {
            return TypedResults.Problem(statusCode: StatusCodes.Status503ServiceUnavailable,
                title: "Регистрация временно недоступна.");
        }

        var account = new Account
        {
            Id = Guid.NewGuid(),
            Username = username!,
            NormalizedUsername = username!.ToUpperInvariant()
        };
        account.PasswordHash = passwordHasher.HashPassword(account, password!);
        database.Accounts.Add(account);

        try
        {
            await database.SaveChangesAsync(cancellationToken);
        }
        catch (DbUpdateException exception) when (exception.InnerException is PostgresException
        {
            SqlState: PostgresErrorCodes.UniqueViolation,
            ConstraintName: IdentityDbContext.UniqueUsernameIndex
        })
        {
            return TypedResults.Problem(statusCode: StatusCodes.Status409Conflict,
                title: "Это имя пользователя уже занято.");
        }

        return TypedResults.Created((string?)null, new RegisterAccountResponse(account.Id));
    }
}

/// <summary>Данные для создания учётной записи.</summary>
internal sealed record RegisterAccountRequest(string? Username, string? Password);

/// <summary>Идентификатор созданной учётной записи.</summary>
internal sealed record RegisterAccountResponse(Guid UserId);
