namespace ImageBoard.Observability;

public static class TelemetryGuard
{
    // ShouldListenTo и InstrumentPublished вызываются синхронно уже в конструкторах.
    // Если один инструмент недоступен, остальные регистрируются независимо.
    public static T? TryCreate<T>(Func<T> create) where T : class
    {
        try
        {
            return create();
        }
        catch (Exception)
        {
            return null;
        }
    }

    // Только для синхронной публикации одного сигнала. Ошибку слушателя нельзя
    // передавать в тот же журнал или подменять ею результат прикладной операции.
    public static void Write<T>(T state, Action<T> publish)
    {
        try
        {
            publish(state);
        }
        catch (Exception)
        {
            // Остальные сигналы отправляются независимо.
        }
    }
}
