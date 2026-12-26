using System.Diagnostics;
using ImageBoard.Observability;
using Microsoft.AspNetCore.Http.Features;

namespace ImageBoard.Api.Middleware;

internal sealed partial class RequestExceptionTelemetry(RequestDelegate next, ILogger<RequestExceptionTelemetry> logger)
{
    public async Task InvokeAsync(HttpContext context)
    {
        try
        {
            await next(context);
        }
        catch (Exception exception) when (!IsDisconnect(context, exception))
        {
            // После начала ответа ASP.NET Core пропускает IExceptionHandler. Наблюдаем оба пути здесь,
            // а формирование ProblemDetails и прерывание начатого ответа оставляем UseExceptionHandler.
            var type = exception.GetType().FullName ?? exception.GetType().Name;
            var request = context.Features.Get<IHttpActivityFeature>()?.Activity;
            request?.SetStatus(ActivityStatusCode.Error);
            request?.SetTag("error.type", type);
            request?.AddEvent(new ActivityEvent("exception", tags: new() { { "exception.type", type } }));

            // Не передаём провайдеру исключение, сообщения вложенных ошибок и пути к исходным файлам.
            TelemetryGuard.Write((logger, type, exception), static error =>
                RequestFailed(error.logger, error.type, new StackTrace(error.exception, fNeedFileInfo: false).ToString()));
            throw;
        }
    }

    private static bool IsDisconnect(HttpContext context, Exception exception) =>
        exception is OperationCanceledException or IOException && context.RequestAborted.IsCancellationRequested;

    [LoggerMessage(EventId = 4001, EventName = "RequestFailed", Level = LogLevel.Error,
        Message = "Ошибка запроса {ExceptionType}. Стек {StackTrace}")]
    private static partial void RequestFailed(ILogger logger, string exceptionType, string stackTrace);
}
