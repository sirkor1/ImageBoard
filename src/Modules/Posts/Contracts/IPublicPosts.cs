namespace ImageBoard.Modules.Posts.Contracts;

/// <summary>Чтение публикаций и проверка доступа к ним.</summary>
public interface IPublicPosts
{
    /// <summary>Проверяет доступ к посту по тем же правилам, что при переходе по прямой ссылке.</summary>
    Task<bool> CanReadAsync(Guid id, CancellationToken cancellationToken);

    /// <summary>Отбирает доступные ID с проверкой видимости поста, автора и сообщества.</summary>
    Task<IReadOnlySet<Guid>> FilterReadableAsync(Guid[] ids, CancellationToken cancellationToken);

    /// <summary>Точное совпадение нормализованного ключа или все видимые публикации.</summary>
    Task<PublicPostBatch> ReadLatestAsync(int count, PublicationBoundary? before, CancellationToken cancellationToken,
        string? tagKey = null, string[]? excludedTags = null);

    /// <summary>Страница одного сообщества с отбором до ограничения размера. null для недоступного сообщества.</summary>
    Task<CommunityPostsPage?> ListCommunityAsync(Guid communityId, PostCursor? before, string[] excludedTags, int pageSize,
        CancellationToken cancellationToken);

    /// <summary>Кандидаты сообщества без текста. null для недоступного сообщества.</summary>
    Task<RankingCandidate[]?> ReadCommunityCandidatesAsync(Guid communityId, PostCursor? before,
        string[] excludedTags, int count, CancellationToken cancellationToken);

    /// <summary>Нескрытые кандидаты по убыванию времени UTC и UUID. Перед выдачей нужны доступные карточки.</summary>
    Task<RankingBatch> ReadCandidatesAsync(int count, PublicationBoundary? before, CancellationToken cancellationToken,
        string[]? excludedTags = null);

    /// <summary>Карточки по ID с повторной проверкой поста, автора и сообщества на момент чтения.</summary>
    Task<IReadOnlyDictionary<Guid, PostPreview>> ReadPreviewsAsync(Guid[] ids, CancellationToken cancellationToken);
}

/// <summary>Непрозрачный снимок публикаций и исключающая граница последней выданной записи.</summary>
public sealed record PublicationBoundary(string Snapshot, DateTimeOffset PublishedAt, Guid Id);

public sealed record PublicPostBatch(string Snapshot, IReadOnlyList<PostPreview> Items);

/// <summary>Карточка доступного поста. Отсутствие сообщества означает публикацию без сообщества.</summary>
public sealed record PostPreview(
    Guid Id, string Preview, DateTimeOffset PublishedAt, PostAuthor Author, PostCommunity? Community, string[] Tags);

/// <summary>Ссылка на публичный профиль автора.</summary>
public sealed record PostAuthor(Guid UserId, string DisplayName);

/// <summary>Ссылка на доступное сообщество.</summary>
public sealed record PostCommunity(Guid Id, string Name);
