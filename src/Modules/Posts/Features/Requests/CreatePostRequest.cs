using System.ComponentModel.DataAnnotations;
using System.Globalization;
using System.Text;
using System.Text.Json.Serialization;
using ImageBoard.Modules.Posts.Domain;

namespace ImageBoard.Modules.Posts.Features;

/// <summary>Текст и место публикации. Явный null означает публикацию без сообщества.</summary>
public sealed record CreatePostRequest(
    [property: JsonRequired] Guid? CommunityId,
    [Required, StringLength(PostLimits.TextMaxLength)] string Text) : IValidatableObject
{
    public string?[]? Tags { get; init; } = [];

    public IEnumerable<ValidationResult> Validate(ValidationContext validationContext)
    {
        if (CommunityId == Guid.Empty)
        {
            yield return new("Выберите место публикации.", [nameof(CommunityId)]);
        }

        if (Text.AsSpan().ContainsAny('\0', '\uFFFE') || !Text.EnumerateRunes().Any(rune =>
            !Rune.IsWhiteSpace(rune) && Rune.GetUnicodeCategory(rune) is not (UnicodeCategory.Control or UnicodeCategory.Format)))
        {
            yield return new("Укажите текст поста.", [nameof(Text)]);
        }
    }
}
