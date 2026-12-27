using System.Globalization;

namespace ImageBoard.Modules.Posts.Contracts;

public sealed record PostCursor(DateTimeOffset PublishedAt, Guid Id)
{
    private static readonly string[] TimeFormats =
        ["yyyy-MM-dd'T'HH:mm:ss.FFFFFFF'Z'", "yyyy-MM-dd'T'HH:mm:ss.FFFFFFFzzz"];

    public static bool TryParse(string? time, Guid? id, out PostCursor? cursor)
    {
        cursor = null;
        if (id is not { } value || value == Guid.Empty ||
            !DateTimeOffset.TryParseExact(time, TimeFormats, CultureInfo.InvariantCulture,
                DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out var timestamp))
            return false;
        cursor = new(timestamp, value);
        return true;
    }
}
