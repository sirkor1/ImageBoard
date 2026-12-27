using System.Buffers.Text;
using System.Globalization;
using System.Security.Cryptography;
using System.Text.Json;
using Microsoft.AspNetCore.DataProtection;

namespace ImageBoard.Modules.Feed.Features;

internal static class FeedParameters
{
    internal static bool TrySize(string? limit, out int size)
    {
        size = 10;
        // TryParse допускает нулевые символы в конце даже с NumberStyles.None.
        return limit is null || (!limit.Contains('\0') &&
            int.TryParse(limit, NumberStyles.None, CultureInfo.InvariantCulture, out size) && size is >= 1 and <= 50);
    }

    internal static T? Decode<T>(IDataProtector protector, string cursor) where T : class
    {
        if (cursor.Length == 0 || !Base64Url.IsValid(cursor) ||
            cursor.Any(c => !char.IsAsciiLetterOrDigit(c) && c is not '-' and not '_'))
        {
            return null;
        }

        try
        {
            return JsonSerializer.Deserialize<T>(protector.Unprotect(cursor));
        }
        catch (CryptographicException)
        {
            return null;
        }
    }
}
