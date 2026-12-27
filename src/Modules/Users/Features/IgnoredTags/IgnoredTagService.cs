using ImageBoard.Modules.Users.Contracts;
using ImageBoard.Modules.Users.Persistence;
using ImageBoard.Observability;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Logging;

namespace ImageBoard.Modules.Users.Features.IgnoredTags;

public sealed partial class IgnoredTagService : IIgnoredTags
{
    private readonly UsersDbContext database;
    private readonly NormalizeTag normalize;
    private readonly OperationObserver observer;
    private readonly ILogger<IgnoredTagService> logger;

    internal IgnoredTagService(UsersDbContext database, NormalizeTag normalize, OperationObserver observer,
        ILogger<IgnoredTagService> logger)
    {
        this.database = database;
        this.normalize = normalize;
        this.observer = observer;
        this.logger = logger;
    }

    public async Task<string[]> ReadAsync(Guid userId, CancellationToken cancellationToken)
    {
        using var operation = observer.Start("users.ignored_tags.read");
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        deadline.CancelAfter(TimeSpan.FromSeconds(2));
        try
        {
            var keys = await database.IgnoredTags.Where(row => row.UserId == userId)
                .OrderBy(row => row.TagKey).Select(row => row.TagKey).ToArrayAsync(deadline.Token);
            operation.Success();
            return keys;
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            operation.Cancelled();
            throw;
        }
        catch (Exception)
        {
            operation.Failure();
            throw;
        }
    }

    internal async Task<bool> SetAsync(Guid userId, string value, bool ignore, CancellationToken cancellationToken)
    {
        using var operation = observer.Start(ignore ? "users.ignored_tags.add" : "users.ignored_tags.remove");
        if (normalize(value) is not { } key)
        {
            operation.Rejected("invalid_tag");
            TelemetryGuard.Write(logger, static log => Rejected(log, "invalid_tag"));
            return false;
        }

        if (ignore)
        {
            await database.Database.ExecuteSqlAsync($"""
                INSERT INTO users.ignored_tags (user_id, tag_key) VALUES ({userId}, {key})
                ON CONFLICT (user_id, tag_key) DO NOTHING
                """, cancellationToken);
        }
        else
        {
            await database.Database.ExecuteSqlAsync($"""
                DELETE FROM users.ignored_tags WHERE user_id = {userId} AND tag_key = {key}
                """, cancellationToken);
        }

        operation.Success();
        TelemetryGuard.Write((logger, ignore), static entry => Saved(entry.logger, entry.ignore));
        return true;
    }

    [LoggerMessage(EventId = 2002, EventName = "IgnoredTagSaved", Level = LogLevel.Information,
        Message = "Настройка темы сохранена. Игнор включён {Enabled}")]
    private static partial void Saved(ILogger logger, bool enabled);

    [LoggerMessage(EventId = 2003, EventName = "IgnoredTagRejected", Level = LogLevel.Information,
        Message = "Изменение настройки темы отклонено. Причина {Reason}")]
    private static partial void Rejected(ILogger logger, string reason);
}
