using System.ComponentModel.DataAnnotations;
using System.Globalization;
using System.Text;
using ImageBoard.Modules.Communities.Domain;

namespace ImageBoard.Modules.Communities.Features;

/// <summary>Название и локальные правила нового сообщества.</summary>
public sealed record CreateCommunityRequest(
    [Required, StringLength(CommunityLimits.NameMaxLength)] string Name,
    [Required, StringLength(CommunityLimits.RulesMaxLength)] string Rules) : IValidatableObject
{
    public IEnumerable<ValidationResult> Validate(ValidationContext validationContext)
    {
        if (!HasContent(Name) || Name.AsSpan().ContainsAny("\r\n\v\f\u0085\u2028\u2029"))
        {
            yield return new("Укажите название в одну строку.", [nameof(Name)]);
        }

        if (!HasContent(Rules))
        {
            yield return new("Укажите текст правил.", [nameof(Rules)]);
        }
    }

    // PostgreSQL не принимает NUL, а Normalize() отклоняет U+FFFE.
    private static bool HasContent(string text) =>
        !text.AsSpan().ContainsAny('\0', '\uFFFE') && text.EnumerateRunes().Any(rune =>
            !Rune.IsWhiteSpace(rune) && Rune.GetUnicodeCategory(rune) is not (UnicodeCategory.Control or UnicodeCategory.Format));
}
