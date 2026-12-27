using System.Text;

namespace ImageBoard.Modules.Posts.Contracts;

/// <summary>Единый ключ темы. Некорректный ввод даёт null без проверки существования публикаций.</summary>
public static class TagKey
{
    public const int MaxLength = 32;
    public const int MaxCount = 5;

    internal static List<string>? NormalizeAll(string?[]? values)
    {
        if (values is not { Length: <= MaxCount }) return null;
        var keys = new List<string>(values.Length);
        foreach (var value in values)
        {
            if (Normalize(value) is not { } key) return null;
            if (!keys.Contains(key)) keys.Add(key);
        }
        return keys;
    }

    public static string? Normalize(string? value)
    {
        if (string.IsNullOrWhiteSpace(value) || value.Contains('\uFFFE')) return null;
        var text = value.Trim();
        if (text.StartsWith('#')) text = text[1..];

        var key = new StringBuilder();
        var length = 0;
        var separator = false;
        foreach (var rune in text.Normalize().EnumerateRunes())
        {
            if (rune.Value is '-' or '_' || Rune.IsWhiteSpace(rune))
            {
                if (length == 0) return null;
                separator = true;
                continue;
            }

            if (!Rune.IsLetterOrDigit(rune)) return null;
            if (separator)
            {
                key.Append('-');
                length++;
                separator = false;
            }
            if (++length > MaxLength) return null;
            key.Append(Rune.ToLowerInvariant(rune));
        }

        return length == 0 || separator ? null : key.ToString();
    }
}
