# Стратегия тестирования

[План развития](ROADMAP.md) · [Соглашения](CONVENTIONS.md)

## Что можно проверить сейчас

Из корня в PowerShell 7 выполни `./scripts/check-docs.ps1`. Скрипт проверяет относительные ссылки Markdown на файлы и каталоги. Внешние адреса и существование заголовков внутри файлов не проверяются. При изменении схем просмотри Mermaid в поддерживающем его редакторе.

[GitHub Actions](../.github/workflows/imageboard-ci.yml) выполняет восстановление пакетов, сборку в конфигурации `Release`, тесты решения и проверку Markdown на `ubuntu-24.04`. Для воспроизведения выполни [команды из README](../README.md#проверки). Для отдельного прогона HTTP-тестов используй `dotnet test tests/Integration/ImageBoard.IntegrationTests.csproj`.

xUnit запускает приложение через `WebApplicationFactory<Program>`. Проверки сверяют ответы с [контрактом диагностики](../contracts/openapi/health.yaml).

- [ApiBootstrapTests](../tests/Integration/ApiBootstrapTests.cs) проверяют анонимный ответ `200 Healthy`, независимость живости от проверок зависимостей и ответ `404` для неизвестных путей.
- [CommunityTests](../tests/Integration/CommunityTests.cs) проверяют [контракт сообществ](../contracts/openapi/communities.yaml), роль создателя, конфликт названий и откат при запрете записи в `communities.memberships`. Для проверки формы и публичной ссылки в широком и мобильном окнах выполни `npm test -- communities.spec.ts` из [frontend/web](../frontend/web/README.md).
- [Проверки членства](../tests/Integration/CommunityTests.Membership.cs) сверяют роль из HTTP с правом публикации через `ICommunityPermissions`, включая конкурентное вступление, выход, запрет выхода владельца и изоляцию сообществ. [Тесты миграций](../tests/Integration/IdentityMigrationTests.cs) проверяют сохранение владельца и права удаления через представление. Для проверки интерфейса выполни `npm test -- membership.spec.ts` из [frontend/web](../frontend/web/README.md).
- [PostTests](../tests/Integration/PostTests.cs) проверяют [контракт публикаций](../contracts/openapi/posts.yaml), публикацию без сообщества, список личных постов, отбор сообществ по сессии, авторство, обновление профиля, ошибки прав и записи, чтение до и после скрытия и телеметрию. Из [frontend/web](../frontend/web/README.md) запусти `npm test -- posts.spec.ts` для проверки выбора, отправки и открытия ссылки.
- [PostgresReadinessTests](../tests/Integration/PostgresReadinessTests.cs) проверяют поведение без строки подключения и при обращении к отсутствующей базе. Отдельный сценарий приостанавливает PostgreSQL с открытым соединением и возобновляет его. На одном экземпляре API ожидаются ответы готовности `200 → 503 → 200` и живость `200` во время отказа.

Фильтр `dotnet test ImageBoard.slnx --filter "Category!=Docker"` оставляет только проверки без контейнеров. Полный прогон требует поддержки `docker pause`. Запуск через AppHost и приём трассировок панелью проверь по [инструкции запуска](../README.md). Для [проверки веб-клиента через Aspire](specifications/0012-aspire-web.md#приёмка) используй реальный API со сменой порта.

### Телеметрия операций

Для [DVP-75](specifications/0010-operation-telemetry.md) запусти из корня `dotnet test tests/Integration -c Release`. Нужны Docker и Go. Без контейнеров доступны [тесты наблюдателя](../tests/Integration/OperationObserverTests.cs) и [обработки ошибок HTTP](../tests/Integration/RequestTelemetryTests.cs). Они проверяют соответствие каждого значения перечисления внешнему имени, длительность в секундах, повторное освобождение, работу без трассировок, параллельность, отмену, сбои слушателей и отправки ответа.

[Тесты сообществ](../tests/Integration/CommunityTests.cs) с PostgreSQL проверяют конкурентное создание, откат при запрете записи роли и фильтрацию текста ошибки БД. [Регистрация](../tests/Integration/AccountRegistrationTests.cs), [вход и выход](../tests/Integration/AccountSessionTests.cs) и [профиль](../tests/Integration/UserProfileTests.cs) проверяют метки, идентификаторы событий и отсутствие данных формы. Принудительный сбой воспроизводи тестом `MembershipInsertFailureRollsBackCommunityAndAllowsRetry` только на изолированной тестовой базе.

#### Проверка в Aspire

1. Запусти [AppHost](../README.md#локальный-запуск). В PowerShell 7 укажи адрес API из панели и выполни команды ниже. Для cookie по HTTP нужен профиль разработки.

   ```powershell
   $api = 'http://localhost:5208'
   $suffix = [guid]::NewGuid().ToString('N').Substring(0, 12)
   $credentials = @{ username = "reader_$suffix"; password = 'Synthetic telemetry demo 281' } | ConvertTo-Json
   $community = @{ name = "Клуб $suffix"; rules = 'Тестовые правила' } | ConvertTo-Json
   $options = @{
       Method = 'Post'
       ContentType = 'application/json'
       WebSession = [Microsoft.PowerShell.Commands.WebRequestSession]::new()
       SkipHttpErrorCheck = $true
   }
   (Invoke-WebRequest "$api/api/identity/accounts" @options -Body $credentials).StatusCode
   (Invoke-WebRequest "$api/api/identity/session" @options -Body $credentials).StatusCode
   1..2 | ForEach-Object { (Invoke-WebRequest "$api/api/communities" @options -Body $community).StatusCode }
   ```

2. Ожидаются `201`, `200`, `201`, `409`. В трассировках ресурса `api` найди оба запроса создания. В дочерних `communities.create` видны `success` и `rejected` с `imageboard.reason=name_taken`. Найди по каждому TraceId структурированный лог `CommunityCreated` или `CommunityNameTaken`. Убедись, что в логах и атрибутах нет значения `$suffix`, пароля и текста правил.
3. Дождись экспорта метрик. В группе `ImageBoard` для `operation=communities.create` счётчик `imageboard.operations` увеличился на два, гистограмма `imageboard.operation.duration` получила два измерения. Успех и отказ различимы по метке `outcome`.
4. В группе `Npgsql` проверь рост числа измерений `db.client.operation.duration` после запроса. В группе `ImageBoard.PostgreSQL` найди `db.client.connection.count` с состояниями `idle` и `used` и суммарный лимит `db.client.connection.max`. У метрик БД не должно быть имени пула, адреса и порта сервера.

Тест `ConnectionMetricsSumPoolsWithoutExposingTheirNames` добавляет два пула с лимитами 3 и 5. Он проверяет рост общего лимита на 8 и переход одного из трёх занятых подключений в свободные. Тест `LimitsPasswordChecksAcrossCaseVariants` сверяет приращения счётчика и двух гистограмм на выходе SDK для ответа `429`. Проверки регистрации в `RequestTelemetryTests` подключают неисправный слушатель до первого запроса.

#### Проверка без AppHost

Подготовь отдельную локальную БД по [инструкции мигратора](../database/README.md), задай подключение API и запусти приёмник OTLP с HTTP/protobuf. В отдельном терминале настрой процесс API, подставив адрес своего приёмника.

```powershell
$env:OTEL_SERVICE_NAME = 'imageboard-api'
$env:OTEL_RESOURCE_ATTRIBUTES = 'service.version=local,deployment.environment.name=development'
$env:OTEL_EXPORTER_OTLP_ENDPOINT = 'http://127.0.0.1:4318'
$env:OTEL_EXPORTER_OTLP_PROTOCOL = 'http/protobuf'
dotnet run --project src/Api
```

Повтори запросы из предыдущего раздела. У приёмника проверь `/v1/logs`, `/v1/traces` и `/v1/metrics`, соответствие TraceId и те же метки. Для проверки фильтрации передай заголовки в одном запросе.

```powershell
$traceId = [guid]::NewGuid().ToString('N')
$headers = @{ traceparent = "00-$traceId-1234567890abcdef-01"; tracestate = 'vendor=PrivateMarker' }
Invoke-WebRequest "$api/api/communities/$([guid]::NewGuid())" -Headers $headers -SkipHttpErrorCheck
```

Для ответа `404` найди HTTP, `communities.get` и `postgresql.command` по `$traceId`. Убедись, что в них отсутствует `PrivateMarker`. Для проверки без экспорта останови процесс, удали из окружения терминала `OTEL_EXPORTER_OTLP_ENDPOINT` и запусти API заново. С новым суффиксом ожидаются те же HTTP-статусы.

### Java-проверки

Из корня выполни `./scripts/test-java.ps1 -Suite Fast`. Для ручного запуска из PR добавь метку `run-java-http-checks` и открой вкладку **Checks**. Запуск из Actions, примеры HTTP-тестов и правила запуска Playwright описаны в [EndToEnd](../tests/EndToEnd/README.md).

Gatling запускается вручную через [workflow](../.github/workflows/imageboard-load.yml) или командой `./scripts/test-java.ps1 -Suite Load`. Параметры запуска на изолированном стенде и путь к отчёту описаны в [Load](../tests/Load/README.md).

### Границы модулей .NET

Запусти `dotnet test tests/Architecture/ImageBoard.ArchitectureTests.csproj` для отдельного прогона без Docker. Проект входит в `ImageBoard.slnx` и при сборке находит проекты в `src/Modules/<Name>/`. Все сборки из одного каталога модуля входят в один узел графа зависимостей.

[Архитектурные тесты](../tests/Architecture/ModuleBoundaryTests.cs) читают метаданные сборок. Между модулями разрешены ссылки на публичные типы из пространства имён `ImageBoard.Modules.<Name>.Contracts` и его вложенных пространств. Связи между модулями также проверяются на циклы. Тестовые примеры воспроизводят разрешённый контракт, ссылки на чужие реализацию, сущность и контекст данных, а также цикл через сборки контрактов.

Сырой SQL, в том числе через EF Core или Dapper, проверяй отдельно в PostgreSQL. Проверки должны выявлять чтение и запись чужих таблиц, а также создание и изменение объектов в чужой схеме миграциями модуля. Для разрешённой проекции проверяй согласованный доступ на чтение и отсутствие записи в схему владельца.

### Миграции PostgreSQL

[`IdentityMigrationTests`](../tests/Integration/IdentityMigrationTests.cs) проверяет миграции на PostgreSQL 18. Сценарии охватывают одновременный запуск, повторный запуск, сохранение данных после перехода с EF, отказ при расхождении схемы, границы внешних ключей и права локального API. [`AccountRegistrationTests`](../tests/Integration/AccountRegistrationTests.cs) сравнивает отображение EF для Identity, Communities и Posts с каталогом PostgreSQL и проверяет регистрацию после миграций. Для этих тестов нужен Go в `PATH`.

`./scripts/check-migrations.ps1` проверяет имена и SQL через goose. В CI параметр `-BaseRef` включает проверку порядка новых версий и неизменности опубликованных файлов. Инструкции по запуску и восстановлению описаны в разделе [Миграции PostgreSQL](../database/README.md).

## Матрица проверок при реализации

| Изменение | Какие проверки нужны | Где размещать |
| --- | --- | --- |
| Бизнес-правило | Обычный случай, границы и запрещённые состояния | Тестовый проект модуля или пакет сервиса |
| Зависимость модуля | Запрет доступа к чужим реализациям и данным, отсутствие циклов | [Architecture](../tests/Architecture/) |
| API и миграции | Реальный HTTP, авторизация, ошибки, миграция и транзакция на PostgreSQL через Testcontainers | [Integration](../tests/Integration/) |
| Событие между .NET и Go | Чтение общего примера обеими сторонами, неизвестное дополнительное поле, дубликат, восстановление после сбоя | [Integration](../tests/Integration/) и тесты потребителя |
| Интерфейс | Критический путь пользователя и отказ в доступе | [EndToEnd](../tests/EndToEnd/) |
| Производительность | Воспроизводимая нагрузка Gatling и сравнение с исходной версией | [Load](../tests/Load/) |

## Сценарии с высоким риском

- Два конкурирующих голоса одного пользователя. После завершения счётчик совпадает с исходными голосами.
- Переход на следующую страницу ленты при новой публикации. Нет повторов в пределах оговорённого снимка.
- Скрытие модератором. Содержимое недоступно читателю по прямому URL, из кеша, поиска, ленты и истории.
- Сбой после записи превью до подтверждения сообщения. Повторное выполнение не создаёт второй логический результат.
- Сбой брокера и восстановление. Подтверждённое изменение не теряется, отставание очереди сокращается.

### История просмотров и ленты

При реализации [DVP-60](https://sirkor.atlassian.net/browse/DVP-60) проверь сценарии [ADR-0004](adr/0004-reading-history.md) в веб-клиенте и на PostgreSQL через Testcontainers.

| Сценарий | Ожидаемый результат |
| --- | --- |
| Предзагрузка, затем быстрое пролистывание | Предзагрузка не ставит отметку. После подтверждения `PostSeen` пост остаётся на открытой странице, исчезает из новой выдачи и не появляется в «Просмотренном» |
| Открытие без предыдущего пролистывания | `PostViewed` исключает пост и добавляет его в историю. Повторное чтение обновляет одну запись |
| Успешный голос до клиентского сигнала, повтор пакета, опоздавший `PostSeen` | `PostEngaged` учитывает просмотр. История не дублируется и не теряет время последнего чтения |
| Один аккаунт на двух устройствах и второй читатель | После подтверждения пост исключён и из «Свежего», и из «Горячего» на обоих устройствах первого читателя. У второго он по-прежнему доступен |
| Пост вышел за пределы истории, затем получил ответ или правку | Он не возвращается в ленты. При наличии прав его можно открыть через комментарии, ответы, оценки и прямую ссылку |
| Все кандидаты порции уже увидены | Курсор продвигается без пропуска следующего подходящего поста. После исчерпания выдачи виден конец ленты без повторов |

## Нагрузочный эксперимент

Начни с малого набора и наращивай его соразмерно машине. Ориентир для большого прогона — 100 тысяч пользователей, 5 тысяч сообществ, 1 миллион постов, 10 миллионов комментариев и 50 миллионов голосов. До 1 000 виртуальных пользователей — параметр эксперимента, а не обещание пропускной способности.

Зафиксируй seed генератора, распределение популярности, объём данных, версии, ресурсы, сценарий прогрева и длительность. Отдельно воспроизведи обычное чтение, вирусный пост, длинную ветку и всплеск голосов. Используй изолированное тестовое окружение.

Сравни p50, p95 и p99 задержки, пропускную способность, долю ошибок, CPU, память, запросы и блокировки БД. Для фоновых операций измерь глубину очереди и возраст старейшего сообщения. После прогона проверь инварианты данных.
