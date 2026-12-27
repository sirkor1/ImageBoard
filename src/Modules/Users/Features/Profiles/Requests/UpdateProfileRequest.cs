using System.ComponentModel.DataAnnotations;
using System.Text.Json.Serialization;
using ImageBoard.Modules.Users.Domain;

namespace ImageBoard.Modules.Users.Features.Profiles;

/// <summary>Отображаемое имя и описание для полной замены настроек публичного профиля.</summary>
public sealed record UpdateProfileRequest(
    [property: JsonRequired] [param: StringLength(ProfileLimits.DisplayNameMaxLength)] string? DisplayName,
    [property: JsonRequired] [param: StringLength(ProfileLimits.BioMaxLength)] string? Bio);
