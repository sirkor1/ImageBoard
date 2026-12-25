namespace ImageBoard.Observability;

public static class TelemetryGuard
{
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
