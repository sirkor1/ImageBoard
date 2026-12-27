namespace ImageBoard.Modules.Users.Contracts;

/// <summary>Преобразование ввода в ключ темы без обращения к данным публикаций.</summary>
public delegate string? NormalizeTag(string? value);
