# ImageBoard

Площадка с сообществами, общей лентой, публикациями, ветками комментариев и голосованием. Вторая цель проекта — на одних и тех же сценариях сравнивать инженерные решения и способы работы с агентами.

**Состояние проекта** — этап 2. Aspire запускает [ASP.NET Core API с телеметрией](docs/specifications/0001-api-bootstrap.md) и [PostgreSQL с проверкой готовности API](docs/specifications/0002-postgresql-readiness.md). В веб-клиенте доступны [регистрация учётной записи](docs/specifications/0005-account-registration.md), [вход с завершением сессии](docs/specifications/0006-identity-session.md), [публичный профиль с редактированием](docs/specifications/0008-user-profile.md), [создание и просмотр сообщества](docs/specifications/0009-communities.md), [вступление и выход](docs/specifications/0011-community-membership.md), [публикация текстовых постов, список в профиле и чтение по ссылке](docs/specifications/0013-text-posts.md), [общая лента «Свежее»](docs/specifications/0014-fresh-feed.md) и [комментарии с ответами на странице поста](docs/specifications/0015-post-comments.md).

## Локальный запуск

Для разработки нужны .NET SDK 10 с `dnx`, Go 1.26 или новее, Node.js 24 с npm, Docker с Linux-контейнерами и доверенный сертификат разработки HTTPS для панели Aspire. Проверь, что `go`, `node` и `npm` доступны в `PATH`. Для первого запуска нужен доступ к NuGet, модулям Go, реестру npm и Docker Hub.

При первой настройке проверь сертификат командой `dotnet dev-certs https --check --trust`. Если проверка не пройдёт, выполни `dotnet dev-certs https --trust` и повтори проверку.

Запусти всё окружение одной командой из корня репозитория.

```powershell
dotnet run --project src/AppHost
```

Открой панель Aspire по ссылке из терминала. Она содержит токен текущего сеанса, не публикуй её. В разделе **Resources / Ресурсы** дождись запуска `web` и перейди по его HTTP-ссылке. Откроется форма регистрации. В карточке `web` доступны логи Next.js. Порт сайта назначает Aspire.

AppHost использует закреплённую версию CLI через [DnxPinned](https://aspire.dev/get-started/aspire-sdk/). Он запускает `postgres:18` и создаёт базу `imageboard` на один сеанс. Процесс `migrator` применяет SQL-миграции goose и выдаёт локальной роли API права на данные. После успешной миграции стартует `api`. Aspire автоматически устанавливает зависимости [веб-клиента](frontend/web/README.md) через npm и после готовности API запускает Next.js в режиме разработки.

Для остановки всего окружения, включая Next.js, нажми **Ctrl+C** в терминале AppHost.

### Проверка API

В панели проверь, что `migrator` завершился с кодом `0`, а `api` находится в состоянии `Running` и `Healthy`. Профили запуска задают порты [API](src/Api/Properties/launchSettings.json) и [панели, приёмника телеметрии и службы ресурсов](src/AppHost/Properties/launchSettings.json).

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

При отдельном запуске `dotnet run --project src/Api` без строки подключения живость доступна, а готовность возвращает `503 Unhealthy`.

## Регистрация и создание сообщества

Запусти AppHost по инструкции выше и открой ссылку ресурса `web`. Зарегистрируйся на `/register`, перейди на `/login`, войди и обнови страницу. Имя пользователя должно остаться на экране.

Для первой публикации сообщество не требуется. Нажми «Написать пост», выбери «Без сообщества», введи текст и опубликуй его. Открой профиль по ссылке на автора и проверь, что пост появился в списке. Вернись в аккаунт.

Нажми «Создать сообщество», укажи название и правила, отправь форму. На странице сообщества нажми «Написать пост», введи текст и выбери «Опубликовать». Скопируй адрес поста. По ссылке на автора проверь, что оба поста видны по одному разу, сначала новый. Открой его из профиля и сравни адрес с сохранённым. Перейди в «Мой аккаунт», нажми «Выйти» и открой скопированный адрес. Проверь текст, имя автора и ссылку на сообщество. Название и правила сообщества также видны без входа.

Открой «Свежее» в шапке сайта без входа. Убедись, что оба поста видны по одному разу, сначала новый. Сравни ссылки с адресами из профиля. Если записей больше десяти, нажми «Показать ещё».

Войди вторым пользователем, открой один из постов и отправь комментарий. Нажми «Ответить» под ним, отправь ответ и обнови страницу. Проверь имя автора и переход по ссылке из ответа к исходному комментарию. После выхода обсуждение остаётся доступным для чтения.

[Рейтинг](docs/specifications/0017-voting.md) виден всем. Войди, поставь минус своему комментарию, затем плюс и нажми плюс повторно. Счётчик меняется на −1, +2 и −1. Клиент обновляет число сразу, сервер после приёма в очередь отвечает 202. После обработки пакета перезагрузи страницу и проверь сохранённый результат. Повтори для поста.

Для отдельного запуска API сначала примени [SQL-миграции](database/README.md), затем задай `ConnectionStrings__imageboard` для роли приложения.

В [инструкции проверки телеметрии](docs/TESTING.md#телеметрия-операций) описано, как найти по `TraceId` причину отказа или сбоя, проверить счётчик и длительность в Aspire и настроить экспорт OTLP без AppHost.

## Проверки

[GitHub Actions](.github/workflows/imageboard-ci.yml) запускает проверки на каждый запрос на слияние. Для [проверки Web](frontend/web/README.md#автоматические-проверки) нужны Node.js 24 и Chromium из Playwright. Для остальных шагов локально нужны .NET SDK 10, Go, PowerShell 7, goose CLI и запущенный Docker в режиме Linux-контейнеров. Тесты применяют миграции в PostgreSQL через Testcontainers и запускают API в памяти.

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

Сначала собираем модульный монолит на ASP.NET Core с PostgreSQL. В первом сквозном сценарии автор публикует пост в сообществе или без него. Другой читатель находит пост в общей ленте, отвечает и голосует. [По правилам общих лент](docs/domain/DOMAIN.md#общие-ленты) публичные посты из обоих источников участвуют в выдаче на равных.

Обработку медиа выносим в Go, когда появится загрузка файлов. Последующие эксперименты оцениваем по измерениям.

Перед изменениями см. [соглашения](docs/CONVENTIONS.md), [журнал архитектурных решений](docs/adr/README.md) и [реестр спецификаций](docs/specifications/README.md).
