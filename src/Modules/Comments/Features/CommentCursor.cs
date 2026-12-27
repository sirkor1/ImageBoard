using System.Security.Cryptography;
using System.Text.Json;
using Microsoft.AspNetCore.DataProtection;

namespace ImageBoard.Modules.Comments.Features;

internal sealed record CommentCursor(Guid PostId, Guid? ParentId, DateTimeOffset CreatedAt, Guid Id)
{
    internal string Encode(IDataProtector protector) => protector.Protect(JsonSerializer.Serialize(this));

    internal static CommentCursor? Decode(IDataProtector protector, string cursor, Guid postId, Guid? parentId)
    {
        if (cursor.Length is 0 or > 1024 || cursor.Any(c => !char.IsAsciiLetterOrDigit(c) && c is not '-' and not '_'))
            return null;

        try
        {
            var value = JsonSerializer.Deserialize<CommentCursor>(protector.Unprotect(cursor));
            return value?.PostId == postId && value.ParentId == parentId ? value : null;
        }
        catch (CryptographicException)
        {
            return null;
        }
    }
}
