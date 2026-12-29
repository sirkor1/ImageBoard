# 0010. Телеметрия прикладных операций

[DVP-75](https://sirkor.atlassian.net/browse/DVP-75) · [Решение в Confluence](https://sirkor.atlassian.net/wiki/spaces/DVP/pages/360753/DVP-75+ImageBoard) · [Этап 2](../ROADMAP.md)

## Результат и границы

Разработчик различает успех, ожидаемый отказ и сбой по сигналам API. HTTP-контракты, владельцы данных, схема PostgreSQL и сигнатуры бизнес-методов остаются прежними. Хранилища телеметрии, другие сервисы и передача контекста из веб-клиента находятся за пределами задачи.

## Журналы до экспорта

По [DVP-163](https://sirkor.atlassian.net/browse/DVP-163) API и фоновые задачи используют фиксированные шаблоны `LoggerMessage`. В консоль и OTLP проходят категории модулей и обработчика ошибок запроса. Для них запрещены пользовательские строки, исходные исключения и данные запроса. Автоматические журналы библиотек и перенос контекста через `BeginScope` отключены. При добавлении категории проверь её поля до разрешения вывода в [ServiceDefaults](../../src/ServiceDefaults/ServiceDefaults.cs).

OTLP передаёт готовое сообщение и исходные структурированные поля. [Обработчик событий](../../src/ServiceDefaults/EventAttributesProcessor.cs) добавляет `event.name` и `event.id` для Loki 3.5.3. Например, для события 1001 остаётся публичный `CommunityId`, а для 1002 — код `Reason=name_taken`. Имя сообщества, правила и идентификатор пользователя в журнал не передаются. [Порядок обновления стенда](../../infrastructure/monitoring/README.md) закреплён в [решении](https://sirkor.atlassian.net/wiki/spaces/DVP/pages/3047425/DVP-163).

## Поведение и контракты

[OperationObserver](../../src/BuildingBlocks/Observability/OperationObserver.cs) использует источник и измеритель `ImageBoard`. Завершение каждой начатой операции добавляет единицу в `imageboard.operations` и длительность в секундах в `imageboard.operation.duration`. Метки обоих измерений одинаковы. При отказе до вызова сервиса прикладной операции нет.

| Операция | Причины отказа | События журнала |
| --- | --- | --- |
| `identity.exists` | — | — |
| `users.profile.exists` | — | — |
| `communities.exists` | — | — |
| `posts.can_read` | `not_found` | — |
| `identity.register` | `username_taken` | 3001 AccountRegistered, 3002 UsernameTaken, 3006 RegistrationUnavailable |
| `identity.signin` | `invalid_credentials`, `rate_limited` | 3003 SignedIn, 3004 SignInRejected |
| `identity.signout` | — | 3005 SignedOut |
| `identity.username` | `not_found` | — |
| `identity.usernames` | — | — |
| `users.profile.display_names` | — | — |
| `users.profile.get` | `not_found` | — |
| `users.profile.update` | `not_found` | 2001 ProfileUpdated |
| `communities.create` | `name_taken`, `account_changed` | 1001 CommunityCreated, 1002 CommunityNameTaken, 1006 CommunityAccountChanged |
| `communities.get` | `not_found` | — |
| `communities.membership.get` | `not_found` | — |
| `communities.join` | `not_found` | 1003 CommunityJoined |
| `communities.leave` | `not_found`, `owner_cannot_leave` | 1004 CommunityLeft, 1005 CommunityLeaveRejected |
| `communities.can_publish` | `not_found`, `not_member` | — |
| `communities.publishable` | — | — |
| `communities.summary` | `not_found` | — |
| `communities.summaries` | — | — |
| `posts.create` | `publishing_denied`, `account_changed` | 5001 PostPublished, 5002 PostPublishingDenied |
| `posts.get` | `not_found` | — |
| `posts.author` | `not_found` | — |
| `posts.community` | `not_found` | — |
| `posts.latest` | — | — |
| `feed.fresh` | `invalid_cursor`, `invalid_limit` | 6001 FreshFeedRejected |
| `feed.hot` | `invalid_cursor`, `invalid_limit`, `snapshot_expired` | 6002 HotFeedRejected |
| `posts.candidates`, `posts.previews`, `voting.post_scores` | — | — |
| `comments.create` | `account_changed`, `post_unavailable`, `parent_not_found`, `depth_limit` | 7001 CommentCreated, 7002 CommentRejected |
| `comments.context` | `post_unavailable`, `not_found` | — |
| `comments.page` | `invalid_limit`, `invalid_cursor`, `post_unavailable`, `parent_not_found` | 7002 CommentRejected |
| `comments.delete` | `account_changed`, `post_unavailable`, `not_found` | 7003 CommentDeleted (author), 7002 CommentRejected |
| `comments.moderate` | `post_unavailable`, `not_found` | 7003 CommentDeleted (moderator), 7002 CommentRejected |
| `comments.list` | `post_unavailable` | — |
| `comments.get` | `post_unavailable`, `not_found` | — |
| `posts.filter_readable`, `comments.filter_active` | — | — |
| `voting.summary` | — | — |
| `voting.enqueue` | `account_changed`, `queue_full` | 8002 VoteRejected |
| `voting.batch` | Недоступные цели пропускаются с причиной `not_found` | 8001 VoteChanged, 8002 VoteRejected, 8003 VoteBatchCompleted, 8004 VoteBatchFailed |
| `comments.active_post` | `not_found` | — |
| `moderation.submit` | `invalid_input`, `not_found`, `account_changed` | 9001 ReportCreated, 9002 ReportRepeated, 9003 ReportRejected |
| `moderation.access` | `account_changed` | 9003 ReportRejected |
| `moderation.queue` | `forbidden`, `invalid_cursor`, `account_changed` | 9003 ReportRejected |
| `communities.moderation_scope`, `posts.moderation_scope` | — | — |
| `posts.hide` | — | 5003 PostHidden только при изменении видимости |
| `moderation.decide` | `invalid_input`, `account_changed`, `forbidden`, `not_found`, `decision_conflict` | 9003 ReportRejected, 9004 DecisionRecorded, 9005 DecisionApplied |
| `moderation.decision` | `account_changed`, `forbidden`, `not_found` | 9003 ReportRejected |
| `reading_history.record` | `account_changed` | 10001 ReadingHistoryRecorded, 10002 ReadingHistoryRejected |
| `reading_history.read` | `invalid_cursor` | 10002 ReadingHistoryRejected |
| `reading_history.filter` | — | Метрики и трассировка на порцию |
| `reading_history.import` | — | 10003 ReadingHistoryImported с размером подтверждённой порции, 10004 ReadingHistoryImportDeferred при сбое фонового переноса (timeout или failed) |

Для успешного персонального отбора гистограммы `imageboard.feed.candidates` и `imageboard.feed.batches` показывают число проверенных кандидатов и порций за запрос. Метки ограничены видом ленты (fresh, hot, community) и результатом (empty, items). Построение общего снимка «Горячего» измеряется отдельно от отбора.

В чтении и обновлении профиля один вызов `GetUsernameAsync` даёт дочернюю операцию `identity.username`. При отсутствии учётной записи Identity и Users фиксируют каждый свой отказ `not_found`. Необработанный сбой оставляет обе операции в `incomplete` и одну запись ошибки на границе запроса. Для диагностики задержки открой в той же трассе дочерний интервал Identity и его `postgresql.command`. Длительность Users уже включает это время, суммировать интервалы нельзя. Пакетный `GetUsernamesAsync` создаёт одну операцию `identity.usernames` независимо от размера списка, без отдельных измерений на каждый UUID.

Проверка видимости для Comments измеряется как `posts.can_read`. Недоступный пост даёт `not_found`. Для запросов `*.exists` результат `false` означает успешное получение признака. По дочерним операциям различимы проверки сообщества, профиля и учётной записи. Прямой GET по-прежнему измеряется как `posts.get`.

Для [членства](0011-community-membership.md) события 1003 и 1004 фиксируют фактическое изменение. Повтор без изменения даёт только успешное измерение и трассировку. Событие 1005 фиксирует отказ владельцу.

Дочерний span носит имя операции и содержит `imageboard.outcome` и при отказе `imageboard.reason`. Для создания сообщества есть событие `communities.membership_prepared`. При ограничении входа дополнительная гистограмма `imageboard.identity.signin.retry_after` показывает назначенную задержку в секундах без меток.

Значения `outcome` — `success`, `rejected`, `failed`, `cancelled` и `incomplete`. Последнее означает выход без явной отметки. Установить причину можно по трассировке запроса. Для оценки доступности используй HTTP-статусы.

Синхронный сбой слушателя прикладной телеметрии может привести к потере отдельного сигнала. Если слушатель выбрасывает исключение при регистрации источника или инструмента, этот сигнал недоступен до перезапуска API. Остальные инструменты регистрируются независимо. Операция сохраняет свой результат или исходное исключение. Завершение span, обновление счётчика и запись длительности выполняются независимо, без повторных попыток. После сбоя начала или завершения span восстанавливается родительский контекст.

При экспорте HTTP, прикладных и PostgreSQL span сохраняется `TraceId`, а входящий `tracestate` очищается. Метрики БД исключают имя пула, адрес и порт сервера. Для провайдера метрик API отключены примеры измерений (exemplars), поскольку в них могут попадать отброшенные метки.

Длительность команд остаётся в группе `Npgsql` с меткой `db.system.name`. [Сборщик подключений](../../src/ServiceDefaults/PostgresConnectionMetrics.cs) при каждом сборе суммирует текущие значения всех пулов Npgsql процесса, включая общий пул модулей и готовности. В группе `ImageBoard.PostgreSQL` метрика `db.client.connection.count` показывает отдельные суммы для `db.client.connection.state=idle` и `used`. Метрика `db.client.connection.max` показывает сумму настроенных лимитов пулов. Исходные ряды этих двух метрик исключены из экспорта, чтобы значения разных пулов не перезаписывали друг друга.

[Middleware API](../../src/Api/Middleware/RequestExceptionTelemetry.cs) записывает ошибку до передачи исключения в `UseExceptionHandler`, в том числе после начала ответа. HTTP-span получает статус Error, тег `error.type` и событие `exception` с типом. Одна запись 4001 RequestFailed содержит тип и стек без сообщений и путей к файлам. Подтверждённое отключение клиента исключено из серверных сбоев. Дочерние операции сохраняют свои результаты.

## Метрики среды выполнения

По [DVP-171](https://sirkor.atlassian.net/browse/DVP-171) [ServiceDefaults](../../src/ServiceDefaults/ServiceDefaults.cs) подписывает провайдер OpenTelemetry на встроенный измеритель `System.Runtime`. Метрики процесса, сборщика мусора, пула потоков, блокировок и JIT поступают по существующему каналу OTLP. Счётчик `dotnet.exceptions` группируется по типу исключения без текста ошибки. Он учитывает и перехваченные исключения. Для оценки сбоев запросов используйте HTTP-статусы на [дашборде API](../../infrastructure/monitoring/README.md#дашборды-grafana).

## Приёмка и передача

- [x] Счётчик и длительность записываются один раз, включая повторный Dispose и отсутствие выборки трассировок.
- [x] Сбой слушателя после сохранения сообщества сохраняет ответ `201` и роль владельца. Сбой измерения задержки входа сохраняет `429` с `Retry-After`.
- [x] Сбой регистрации источника или одного инструмента сохраняет ответ первого запроса и остальные сигналы.
- [x] Для ответа `429` экспортёр SDK получает счётчик, длительность и задержку повторного входа. Для нескольких пулов проверены суммарные лимиты, занятые и свободные подключения.
- [x] Экспортёр получает длительность команд и число подключений Npgsql без реквизитов БД. Синтетический маркер из `tracestate` отсутствует во всей трассировке.
- [x] Конкурентное создание и повтор дают один успех и два отказа. Ошибка сохранения откатывает транзакцию и оставляет дочернюю операцию в `incomplete`.
- [x] Стабильные имена, коды событий и исключение чувствительных данных проверяются тестами.
- [x] [Инструкция проверки](../TESTING.md#телеметрия-операций) охватывает Aspire и автономный запуск с OTLP.

При изменении версий ASP.NET Core, OpenTelemetry и Npgsql повтори проверки автоматических логов, тегов и событий. Для отключения экспорта достаточно убрать адрес OTLP и перезапустить API. Откат приложения не требует миграций.
