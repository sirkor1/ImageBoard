namespace ImageBoard.Modules.Users.Contracts;

public interface IIgnoredTags
{
    /// <summary>Актуальный набор для одного запроса. При сбое чтения исключение получает вызывающий модуль.</summary>
    Task<string[]> ReadAsync(Guid userId, CancellationToken cancellationToken);
}
