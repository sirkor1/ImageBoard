using System.Diagnostics.CodeAnalysis;
using System.Text.RegularExpressions;

namespace ImageBoard.Modules.Identity.Features;

internal static class AccountCredentials
{
    private static readonly Regex UsernamePattern = new(@"\A[A-Za-z0-9_]{3,32}\z", RegexOptions.NonBacktracking);

    public static bool IsValidUsername([NotNullWhen(true)] string? username) =>
        username is not null && UsernamePattern.IsMatch(username);

    public static bool IsValidPassword([NotNullWhen(true)] string? password) =>
        password is not null && password.Length <= 256 && !string.IsNullOrWhiteSpace(password)
        && password.EnumerateRunes().Count() is >= 15 and <= 128;
}
