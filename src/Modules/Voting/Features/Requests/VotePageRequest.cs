using System.ComponentModel.DataAnnotations;

namespace ImageBoard.Modules.Voting.Features;

public sealed record VotePageRequest([Required, MinLength(1), MaxLength(50)] Guid[] Ids) : IValidatableObject
{
    public IEnumerable<ValidationResult> Validate(ValidationContext validationContext)
    {
        if (Ids.Contains(Guid.Empty)) yield return new("Укажите ненулевые UUID.", [nameof(Ids)]);
    }
}
