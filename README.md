# ImageBoard

Площадка с сообществами, общей лентой, публикациями, ветками комментариев и голосованием. Вторая цель проекта — на одних и тех же сценариях сравнивать инженерные решения и способы работы с агентами.

**Состояние проекта** — этап 2. Aspire запускает [ASP.NET Core API с телеметрией](docs/specifications/0001-api-bootstrap.md) и [PostgreSQL с проверкой готовности API](docs/specifications/0002-postgresql-readiness.md). В веб-клиенте доступны [регистрация учётной записи](docs/specifications/0005-account-registration.md), [вход с завершением сессии](docs/specifications/0006-identity-session.md), [публичный профиль с редактированием](docs/specifications/0008-user-profile.md), [создание и просмотр сообщества](docs/specifications/0009-communities.md), [вступление и выход](docs/specifications/0011-community-membership.md).

## Локальный запуск

Нужны .NET SDK 10 с `dnx`, Go 1.26 или новее в `PATH`, Docker с Linux-контейнерами и доверенный сертификат разработки HTTPS для панели Aspire. Для первого запуска нужен доступ к NuGet, модулям Go и Docker Hub. AppHost запускает закреплённую версию CLI через [DnxPinned](https://aspire.dev/get-started/aspire-sdk/).

Выполни команды из корня репозитория. Если проверка сертификата не пройдёт, настрой сертификат разработки командой `dotnet dev-certs https --trust` и повтори проверку.

```powershell
docker version
go version
dotnet dev-certs https --check --trust
dotnet build ImageBoard.slnx
dotnet run --project src/AppHost
```

AppHost запускает `postgres:18` и создаёт базу `imageboard`. После готовности PostgreSQL отдельный процесс `migrator` применяет SQL-миграции goose и выдаёт локальной роли API права на данные. API стартует после успешного завершения мигратора. Данные контейнера рассчитаны на один сеанс.

Открой ссылку входа в панель из вывода AppHost. Она содержит токен текущего сеанса, не публикуй её. В разделе **Resources / Ресурсы** проверь, что `migrator` завершился с кодом `0`, а API находится в состоянии `Running` и `Healthy`. Скопируй HTTP-адрес API. Профили запуска задают порты [API](src/Api/Properties/launchSettings.json) и [панели, приёмника телеметрии и службы ресурсов](src/AppHost/Properties/launchSettings.json).

В другом терминале PowerShell 7 проверь API. Если адрес в панели отличается, подставь его в первую строку.

```powershell
$api = 'http://localhost:5208'
Invoke-WebRequest "$api/health/live" | Select-Object StatusCode, Content
Invoke-WebRequest "$api/health/ready" | Select-Object StatusCode, Content
Invoke-WebRequest "$api/missing" -SkipHttpErrorCheck | Select-Object StatusCode
```

Ожидаются два ответа `200 Healthy` и один `404`. В разделе **Traces / Трассировки** найди запрос `GET` ресурса `api` со статусом `404`. Фактический URL исключён из экспорта. Для известных маршрутов есть шаблон `http.route`. Проверки живости и готовности исключены из трассировки.

### Отказ и восстановление PostgreSQL

Сверь имя контейнера с ресурсом `postgres` текущего сеанса в панели Aspire. Приостанови только этот контейнер. Во время паузы ожидаются `503 Unhealthy` для готовности и `200 Healthy` для живости. После снятия паузы готовность возвращается к `200 Healthy` без перезапуска API.

```powershell
docker ps --filter ancestor=postgres:18 --format '{{.ID}} {{.Names}}'
$postgres = Read-Host 'ID контейнера PostgreSQL текущего сеанса'
docker pause $postgres
if ($LASTEXITCODE -ne 0) { throw 'Не удалось приостановить контейнер' }
try {
    Invoke-WebRequest "$api/health/ready" -SkipHttpErrorCheck | Select-Object StatusCode, Content
    Invoke-WebRequest "$api/health/live" | Select-Object StatusCode, Content
} finally {
    docker unpause $postgres
}
Invoke-WebRequest "$api/health/ready" | Select-Object StatusCode, Content
```

Для остановки API, PostgreSQL и панели нажми **Ctrl+C** в терминале AppHost. При отдельном запуске `dotnet run --project src/Api` без строки подключения живость доступна, а готовность возвращает `503 Unhealthy`.

## Регистрация и создание сообщества

Запусти AppHost по инструкции выше. В другом терминале запусти [веб-клиент](frontend/web/README.md) и открой `/register`. Возьми HTTP-адрес API из панели Aspire, если он отличается от `http://localhost:5208`. После регистрации открой `/login`, войди и обнови страницу.

Нажми «Создать сообщество», укажи название и правила, отправь форму. Скопируй адрес открывшейся страницы. Перейди в «Мой аккаунт», нажми «Выйти» и открой скопированный адрес. Название и правила должны быть видны и без входа.

Для отдельного запуска API сначала примени [SQL-миграции](database/README.md), затем задай `ConnectionStrings__imageboard` для роли приложения.

В [инструкции проверки телеметрии](docs/TESTING.md#телеметрия-операций) описано, как найти по `TraceId` причину отказа или сбоя, проверить счётчик и длительность в Aspire и настроить экспорт OTLP без AppHost.

## Проверки

[GitHub Actions](.github/workflows/imageboard-ci.yml) запускает проверки на каждый запрос на слияние. Для такого же прогона локально нужны .NET SDK 10, Go, PowerShell 7, goose CLI и запущенный Docker в режиме Linux-контейнеров. Тесты применяют миграции в PostgreSQL через Testcontainers и запускают API в памяти.

```powershell
dotnet restore ImageBoard.slnx
dotnet build ImageBoard.slnx --configuration Release --no-restore
dotnet test ImageBoard.slnx --configuration Release --no-build --logger "console;verbosity=normal"
./scripts/check-migrations.ps1
./scripts/check-docs.ps1
```

При первом прогоне нужны доступ к NuGet для восстановления пакетов и доступ к Docker Hub для загрузки образов PostgreSQL и Ryuk. Журнал тестов показывает число выполненных сценариев по каждому тестовому проекту.

Без Docker можно выполнить часть проверок командой `dotnet test ImageBoard.slnx --filter "Category!=Docker"`. Она пропускает [сценарии с реальной БД](docs/TESTING.md).

[Быстрые Java-проверки](tests/EndToEnd/README.md) можно запустить вручную из PR или из GitHub Actions. [Симуляция Gatling](tests/Load/README.md) также запускается вручную.

## С чего начать разработку

1. Прочитать [правила для агентов](AGENTS.md) и инструкции в области своей задачи.
2. Свериться с [архитектурой](docs/architecture/ARCHITECTURE.md) и [границами доменов](docs/domain/DOMAIN.md).
3. Выбрать задачу из [плана развития](docs/ROADMAP.md) и определить проверки по [стратегии тестирования](docs/TESTING.md).

## Карта репозитория

| Путь | Назначение |
| --- | --- |
| [src/](src/) | .NET 10, API, хост Aspire, общие настройки, фоновые задачи и модули |
| [services/](services/) | Отдельные сервисы на Go для медиа и аналитики |
| [frontend/web/](frontend/web/) | Веб-клиент на Next.js и TypeScript |
| [contracts/](contracts/) | Публичный HTTP API, события и будущие gRPC-контракты |
| [database/](database/) | Мигратор goose, общий bootstrap PostgreSQL и инструкция по обновлению |
| [tests/](tests/) | Архитектурные, интеграционные, сквозные и нагрузочные проверки |
| [infrastructure/](infrastructure/) | Локальное окружение, наблюдаемость и будущие эксперименты с развёртыванием |
| [scripts/](scripts/) | Воспроизводимые локальные проверки |
| [docs/](docs/) | Проектные решения, предметная область, план и задания |

## Как развиваем систему

Сначала собираем модульный монолит на ASP.NET Core с PostgreSQL. Первый сквозной пользовательский сценарий — опубликовать пост в сообществе, увидеть его в ленте, ответить и проголосовать. Обработку медиа выносим в Go, когда появится загрузка файлов. Последующие эксперименты оцениваем по измерениям.

Перед изменениями см. [соглашения](docs/CONVENTIONS.md), [журнал архитектурных решений](docs/adr/README.md) и [реестр спецификаций](docs/specifications/README.md).
