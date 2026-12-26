namespace ImageBoard.Modules.Posts.Contracts;

/// <summary>Публичные посты в порядке убывания времени UTC и UUID. Доступ проверяется при каждом чтении.</summary>
public interface IPublicPosts
{
    Task<PublicPostBatch> ReadLatestAsync(int count, PublicationBoundary? before, CancellationToken cancellationToken);
}

/// <summary>Непрозрачный снимок публикаций и исключающая граница последней выданной записи.</summary>
public sealed record PublicationBoundary(string Snapshot, DateTimeOffset PublishedAt, Guid Id);

public sealed record PublicPostBatch(string Snapshot, IReadOnlyList<PostPreview> Items);

/// <summary>Карточка доступного поста. Отсутствие сообщества означает публикацию без сообщества.</summary>
public sealed record PostPreview(
    Guid Id, string Preview, DateTimeOffset PublishedAt, PostAuthor Author, PostCommunity? Community);

/// <summary>Ссылка на публичный профиль автора.</summary>
public sealed record PostAuthor(Guid UserId, string DisplayName);

/// <summary>Ссылка на доступное сообщество.</summary>
public sealed record PostCommunity(Guid Id, string Name);
