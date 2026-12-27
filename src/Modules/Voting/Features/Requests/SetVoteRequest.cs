using System.ComponentModel.DataAnnotations;
using System.Text.Json.Serialization;

namespace ImageBoard.Modules.Voting.Features;

public sealed record SetVoteRequest(
    [property: JsonRequired, JsonNumberHandling(JsonNumberHandling.Strict)]
    [Range(-1, 1)] short Value);
