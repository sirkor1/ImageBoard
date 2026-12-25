# 0010. Телеметрия прикладных операций

[DVP-75](https://sirkor.atlassian.net/browse/DVP-75) · [Решение в Confluence](https://sirkor.atlassian.net/wiki/spaces/DVP/pages/360753/DVP-75+ImageBoard) · [Этап 2](../ROADMAP.md)

## Результат и границы

Разработчик различает успех, ожидаемый отказ и сбой по сигналам API. HTTP-контракты, владельцы данных, схема PostgreSQL и сигнатуры бизнес-методов остаются прежними. Хранилища телеметрии, другие сервисы и передача контекста из веб-клиента находятся за пределами задачи.

## Поведение и контракты

[OperationObserver](../../src/BuildingBlocks/Observability/OperationObserver.cs) использует источник и измеритель `ImageBoard`. Завершение каждой начатой операции добавляет единицу в `imageboard.operations` и длительность в секундах в `imageboard.operation.duration`. Метки обоих измерений одинаковы. При отказе до вызова сервиса прикладной операции нет.

| Операция | Причины отказа | События журнала |
| --- | --- | --- |
| `identity.register` | `username_taken` | 3001 AccountRegistered, 3002 UsernameTaken, 3006 RegistrationUnavailable |
| `identity.signin` | `invalid_credentials`, `rate_limited` | 3003 SignedIn, 3004 SignInRejected |
| `identity.signout` | — | 3005 SignedOut |
| `users.profile.get` | `not_found` | — |
| `users.profile.update` | `not_found` | 2001 ProfileUpdated |
| `communities.create` | `name_taken` | 1001 CommunityCreated, 1002 CommunityNameTaken |
| `communities.get` | `not_found` | — |

Дочерний span носит имя операции и содержит `imageboard.outcome` и при отказе `imageboard.reason`. Для создания сообщества есть событие `communities.membership_prepared`. При ограничении входа дополнительная гистограмма `imageboard.identity.signin.retry_after` показывает назначенную задержку в секундах без меток.

Значения `outcome` — `success`, `rejected`, `failed`, `cancelled` и `incomplete`. Последнее означает выход без явной отметки. Установить причину можно по трассировке запроса. Для оценки доступности используй HTTP-статусы.

[Middleware API](../../src/Api/Middleware/RequestExceptionTelemetry.cs) записывает ошибку до передачи исключения в `UseExceptionHandler`, в том числе после начала ответа. HTTP-span получает статус Error, тег `error.type` и событие `exception` с типом. Одна запись 4001 RequestFailed содержит тип и стек без сообщений и путей к файлам. Подтверждённое отключение клиента исключено из серверных сбоев. Дочерние операции сохраняют свои результаты.

## Приёмка и передача

- [x] Счётчик и длительность записываются один раз, включая повторный Dispose и отсутствие выборки трассировок.
- [x] Конкурентное создание и повтор дают один успех и два отказа. Ошибка сохранения откатывает транзакцию и оставляет дочернюю операцию в `incomplete`.
- [x] Стабильные имена, коды событий и исключение чувствительных данных проверяются тестами.
- [x] [Инструкция проверки](../TESTING.md#телеметрия-операций) охватывает Aspire и автономный запуск с OTLP.

При изменении версий ASP.NET Core, OpenTelemetry и Npgsql повтори проверки автоматических логов, тегов и событий. Для отключения экспорта достаточно убрать адрес OTLP и перезапустить API. Откат приложения не требует миграций.
