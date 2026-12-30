# Миграции PostgreSQL

[ADR-0003](../docs/adr/0003-postgresql-migrations.md) · [DVP-59](https://sirkor.atlassian.net/browse/DVP-59)

## Диагностика ошибок

При отказе мигратор указывает этап. Для ошибки PostgreSQL ищи `SQLSTATE`, для сбоя выполнения goose — `version`. Если сервер вернул `position`, отсчёт идёт с единицы от начала ошибочного оператора. Например, для `22P02` проверь преобразование типа в SQL-файле с указанной версией. Значение, которое не удалось преобразовать, может содержать персональные данные. Мигратор исключает из журнала текст ошибки сервера, SQL, реквизиты подключения и пути. Для межмодульного ключа остаётся направление между известными схемами.

## Выпуск на APP

Для проверки и применения используется один [образ Go](../infrastructure/release/migrator.Dockerfile) с SQL выбранной ревизии. [Одноразовый сервис Compose](../infrastructure/release/migrator.yml) подключается к внешней сети APP. Его запускает [команда выпуска](../scripts/release/schema.py). Вручную выполнять команды на VPS не требуется.

- `-phase plan` возвращает JSON с массивами `applied` и `pending`. Идентификатор включает фазу и версию, например `users/20310101010101`. Порядок соответствует Up. На пустой базе проверка не создаёт таблицы.
- `-phase release` повторно проверяет историю всех фаз до выдачи прав и запускает goose Up под раздельными ролями. Неизвестная версия, пропуск, повтор или запись с признаком отмены останавливают выпуск.
- `-phase history` читает применённые версии для сверки с журналом, в том числе при возврате совместимого старого приложения. `-phase inspect` возвращает отпечатки объектов, истории и данных для сверки восстановления.

[Правила допуска](../docs/specifications/0024-release.md#migrate-up) и журнал результата остаются ответственностью выпуска.

## Порядок запуска

Мигратор использует Go 1.26 и библиотеку goose. Сначала миграции из [`bootstrap/`](bootstrap/) создают схемы `identity`, `users`, `communities`, `posts`, `comments`, `voting`, `moderation` и `reading_history` и ведут историю в `public.goose_db_version`. Затем последовательно применяются миграции [Identity](../src/Modules/Identity/Persistence/Migrations/), [Users](../src/Modules/Users/Persistence/Migrations/), [Communities](../src/Modules/Communities/Persistence/Migrations/), [Posts](../src/Modules/Posts/Persistence/Migrations/), [Comments](../src/Modules/Comments/Persistence/Migrations/), [Voting](../src/Modules/Voting/Persistence/Migrations/), [Moderation](../src/Modules/Moderation/Persistence/Migrations/) и [ReadingHistory](../src/Modules/ReadingHistory/Persistence/Migrations/) с отдельной историей `goose_db_version` в каждой схеме. Goose удерживает сеансовую advisory-блокировку PostgreSQL на время чтения истории и применения каждой группы. При закрытии соединения PostgreSQL освобождает блокировку.

При запуске через Aspire ресурс `migrator` выполняет все группы после готовности базы. Он готовит локальную роль `imageboard_api`, а API получает её сгенерированный пароль через `PGPASSWORD`. Права роли совпадают с правами для развёртывания ниже. При ненулевом коде мигратора Aspire оставляет API в ожидании.

## Выпуск по DVP-65

[Порядок и проверка риска](../docs/specifications/0024-release.md) используют режим `-phase history` для чтения всех историй и `-phase release` для единого Migrate Up. Приложение получает только права на данные, локальный пароль в режиме выпуска не используется. Роли `ib_bootstrap`, `ib_<имя схемы>` и `imageboard_api` создаёт администратор заранее. У них нет SUPERUSER, CREATEDB и CREATEROLE. База принадлежит ib_bootstrap. Назначать членство в других ролях этим пользователям нельзя. Имена переменных подключений и отрицательный прогон описаны в инструкции выпуска.

## Развёртывание

Собери `go build -o imageboard-migrator .` из `database/migrator`. Заданию миграции нужны каталоги SQL с теми же относительными путями, что в репозитории. Запускай по одному заданию на базу до старта нового API. Передавай подключение мигратору в `IMAGEBOARD_MIGRATOR_DSN` как строку PostgreSQL из хранилища секретов. Для каждой фазы подставляй подключение соответствующей роли.

1. Выполни `imageboard-migrator -root <каталог-поставки> -phase bootstrap` от имени владельца базы. История bootstrap и создание схем требуют его привилегий.
2. Выдай мигратору Identity `USAGE` и `CREATE` в схеме `identity`. Для существующих объектов передай этой роли владение таблицей Identity после сверки структуры на копии. Выполни `imageboard-migrator -root <каталог-поставки> -phase identity` с её подключением.
3. Выдай мигратору Users `USAGE` и `CREATE` в схеме `users`. Выполни `imageboard-migrator -root <каталог-поставки> -phase users` с её подключением.
4. Выдай мигратору Communities `USAGE` и `CREATE` в схеме `communities`. Выполни `imageboard-migrator -root <каталог-поставки> -phase communities` с её подключением.
5. Выдай мигратору Posts `USAGE` и `CREATE` в схеме `posts`. Выполни `imageboard-migrator -root <каталог-поставки> -phase posts` с её подключением.
6. Выдай мигратору Comments `USAGE` и `CREATE` в схеме `comments`. Перед [обновлением существующих обсуждений](#обновление-обсуждений-dvp-19) останови запись комментариев через прежний API. Выполни `imageboard-migrator -root <каталог-поставки> -phase comments` с подключением мигратора.
7. Выдай мигратору Voting `USAGE` и `CREATE` в схеме `voting`. Выполни `imageboard-migrator -root <каталог-поставки> -phase voting`. Для `imageboard_api` нужны `USAGE` в схеме, `SELECT, INSERT, UPDATE (score)` на `voting.scores` и `SELECT, INSERT, UPDATE (value), DELETE` на `voting.votes`. При откате приложения сохрани таблицы и историю миграций.
8. Выдай мигратору Moderation `USAGE` и `CREATE` в схеме `moderation`. Выполни `imageboard-migrator -root <каталог-поставки> -phase moderation`. Для `imageboard_api` нужны `USAGE` в схеме и `SELECT, INSERT` на `moderation.reports` и `moderation.decisions`. Для [решений](../docs/adr/0008-moderation-decisions.md) после миграции `20261227204900` выполни `GRANT UPDATE (status) ON moderation.reports TO imageboard_api` и `GRANT UPDATE (is_hidden) ON posts.posts TO imageboard_api`. Не выдавай UPDATE или DELETE на журнал. Перед откатом заверши прерванные скрытия, сохрани решения, жалобы, видимость и историю миграций. Откат схемы после первого решения заблокирован.
9. Для [истории чтения](../docs/adr/0010-reading-engagements.md) примени bootstrap и фазы `comments`, `voting`, `reading_history` до запуска новой версии API. Мигратору ReadingHistory нужны `USAGE, CREATE` в схеме `reading_history`, роли API — `USAGE` и `SELECT, INSERT, UPDATE (viewed_at)` на `reading_history.marks`. На таблицы `comments.pending_views` и `voting.pending_views` роли API нужны `SELECT, INSERT, UPDATE (viewed_at), DELETE`. При откате приложения сохрани таблицы и истории goose.
10. Выдай `imageboard_api` право `USAGE` в схемах `identity`, `users`, `communities`, `posts` и `comments`. Для `identity.accounts`, `communities.communities`, `communities.memberships`, `posts.posts` и `comments.comments` нужны `SELECT` и `INSERT`, для `identity.sessions` также `DELETE`, для `users.profiles` — `SELECT`, `INSERT` и `UPDATE`. Для [выхода из сообщества](../docs/specifications/0011-community-membership.md) выдай `SELECT, DELETE` на представление `communities.removable_memberships`. Прямое удаление из `communities.memberships` должно оставаться запрещённым. Для удаления текста комментария выполни `GRANT UPDATE (text, status) ON comments.comments TO imageboard_api`. Оставь запрещёнными изменение остальных столбцов и `DELETE` из этой таблицы. Запусти API с `ConnectionStrings__imageboard` для этой роли.

Продолжай выкладку после кода `0` всех фаз. Мигратор отклоняет внешние ключи между схемами модулей. Связь между членством и сообществом находится внутри схемы `communities`. Для отката приложения к версии без сообществ оставь обе таблицы и историю в базе.

Ответ ссылается на родителя внутри схемы `comments` по паре из UUID поста и комментария. При откате к версии без обсуждений сохрани `comments.comments` и `comments.goose_db_version`.

## Теги и личные настройки DVP-78–81

Выполни фазы [Users](../src/Modules/Users/Persistence/Migrations/20261227224000_ignored_tags.sql) и [Posts](../src/Modules/Posts/Persistence/Migrations/20261227223000_post_tags.sql) до обновления API. В локальном окружении права выдаёт мигратор. При отдельном развёртывании выдай роли приложения только необходимые права на новые таблицы.

```sql
GRANT SELECT, INSERT, DELETE ON users.ignored_tags TO imageboard_api;
GRANT SELECT, INSERT ON posts.post_tags TO imageboard_api;
```

Старые посты не требуют переноса данных. Сверь доступность прежних записей и пустые теги у них. Отдельно проверь чтение настроек с ролью API. Успешный ответ ленты возможен и при отсутствии прав на новую таблицу Users. При откате приложения сохрани обе таблицы.

## Список постов сообщества DVP-84

В фазе `posts` [миграция 20261227213400](../src/Modules/Posts/Persistence/Migrations/20261227213400_index_community_posts.sql) создаёт частичный индекс по сообществу, времени и ID для нескрытых постов в сообществах. Обычный `CREATE INDEX` задерживает запись на время построения. Для большой таблицы проверь длительность на копии и выбери окно обновления. Права роли API остаются прежними. При откате приложения индекс совместим с предыдущей версией. Если нужно убрать только его, выполни шаг Down этой миграции, пока она последняя в истории Posts.

## Обновление обсуждений DVP-19

[Миграция глубины и статуса](../src/Modules/Comments/Persistence/Migrations/20261227164519_add_comment_depth_status.sql) в одной транзакции обновляет все строки и блокирует таблицу на время переноса. Сначала проверь длительность и результат на копии базы. Для каждой ветки глубина начинается с нуля и сохраняется даже за пределами лимита новых ответов. Все прежние реплики получают статус `0` (активна). Сверь число записей, UUID и связи с родителями до и после миграции.

Для старых реплик глубже 32 767 миграция записывает в `depth` верхнюю границу `smallint`, а в `legacy_depth` типа `integer` сохраняет точную глубину. У остальных реплик `legacy_depth` равен `NULL`. Для сверки используй `COALESCE(legacy_depth, depth)`. Чтобы на каждом уровне длинной цепочки искать ответы по индексу `ix_comments_post_parent_created`, миграция отключает соединения по хешу и слиянием только в своей транзакции.

Если у ветки нет пути к корню, PostgreSQL откатит транзакцию. Проверь связи по `post_id` и `parent_id` и историю `comments.goose_db_version`. После устранения причины повтори фазу `comments`.

Столбцы `depth` и `status` обязательны. Ни один из трёх новых столбцов не имеет значения по умолчанию. Возобнови запись только через API версии 1.4.0 или совместимой с ней. Предыдущий веб-клиент может обращаться к новому API. При сбое после выкладки сохраняй схему и исправляй API. Если уже есть удалённые реплики, `Down` отклонит потерю статуса. Исходный текст удалённой реплики восстановить из таблицы нельзя.

## Переход с EF и восстановление

На базе с применённой начальной EF-миграцией сначала сделай резервную копию и проверь переключение на её копии. Останови экземпляры, которые запускают EF-миграцию при старте. SQL goose проверяет колонки, ограничения `NULL`, генерацию значений, первичный ключ, collation и уникальный индекс. При совпадении он регистрирует начальную версию в истории goose и сохраняет строки и прежнюю историю EF для диагностики.

При расхождении мигратор выдаёт ненулевой код. Проверь сообщение, таблицу и обе истории версий. Исправь расхождение на копии, проверь UUID и уникальность имён, затем повтори запуск. Bootstrap, уже завершившийся в предыдущем запуске, пропускает применённые версии. Транзакционная миграция Identity откатывает свои изменения при сбое.

При частично выполненной нетранзакционной миграции сначала сверяй состояние объектов PostgreSQL с ожидаемым SQL. Восстанови согласованное состояние отдельным проверенным исправлением. Для отката приложения используй версию с совместимой схемой и отключёнными EF-миграциями. Восстановление данных выполняй из проверенной резервной копии.

## Проверки

Для локальной проверки файлов поставь goose CLI той же версии, что в [go.mod](migrator/go.mod), и запусти `./scripts/check-migrations.ps1` из корня. В CI скрипт дополнительно сверяет новые версии с целевой веткой и отклоняет изменения опубликованных файлов. Интеграционные тесты запускают этот же мигратор на Testcontainers.
