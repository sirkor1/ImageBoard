# Миграции PostgreSQL

[ADR-0003](../docs/adr/0003-postgresql-migrations.md) · [DVP-59](https://sirkor.atlassian.net/browse/DVP-59)

## Порядок запуска

Мигратор использует Go 1.26 и библиотеку goose. Сначала миграции из [`bootstrap/`](bootstrap/) создают схемы `identity`, `users`, `communities`, `posts` и `comments` и ведут историю в `public.goose_db_version`. Затем последовательно применяются миграции [Identity](../src/Modules/Identity/Persistence/Migrations/), [Users](../src/Modules/Users/Persistence/Migrations/), [Communities](../src/Modules/Communities/Persistence/Migrations/), [Posts](../src/Modules/Posts/Persistence/Migrations/) и [Comments](../src/Modules/Comments/Persistence/Migrations/) с отдельной историей `goose_db_version` в каждой схеме. Goose удерживает сеансовую advisory-блокировку PostgreSQL на время чтения истории и применения каждой группы. При закрытии соединения PostgreSQL освобождает блокировку.

При запуске через Aspire ресурс `migrator` выполняет все группы после готовности базы. Он готовит локальную роль `imageboard_api`, а API получает её сгенерированный пароль через `PGPASSWORD`. Права роли совпадают с правами для развёртывания ниже. При ненулевом коде мигратора Aspire оставляет API в ожидании.

## Развёртывание

Собери `go build -o imageboard-migrator .` из `database/migrator`. Заданию миграции нужны каталоги SQL с теми же относительными путями, что в репозитории. Запускай по одному заданию на базу до старта нового API. Передавай подключение мигратору в `IMAGEBOARD_MIGRATOR_DSN` как строку PostgreSQL из хранилища секретов. Для каждой фазы подставляй подключение соответствующей роли.

1. Выполни `imageboard-migrator -root <каталог-поставки> -phase bootstrap` от имени владельца базы. История bootstrap и создание схем требуют его привилегий.
2. Выдай мигратору Identity `USAGE` и `CREATE` в схеме `identity`. Для существующих объектов передай этой роли владение таблицей Identity после сверки структуры на копии. Выполни `imageboard-migrator -root <каталог-поставки> -phase identity` с её подключением.
3. Выдай мигратору Users `USAGE` и `CREATE` в схеме `users`. Выполни `imageboard-migrator -root <каталог-поставки> -phase users` с её подключением.
4. Выдай мигратору Communities `USAGE` и `CREATE` в схеме `communities`. Выполни `imageboard-migrator -root <каталог-поставки> -phase communities` с её подключением.
5. Выдай мигратору Posts `USAGE` и `CREATE` в схеме `posts`. Выполни `imageboard-migrator -root <каталог-поставки> -phase posts` с её подключением.
6. Выдай мигратору Comments `USAGE` и `CREATE` в схеме `comments`. Выполни `imageboard-migrator -root <каталог-поставки> -phase comments` с её подключением.
7. Выдай `imageboard_api` право `USAGE` в схемах `identity`, `users`, `communities`, `posts` и `comments`. Для `identity.accounts`, `communities.communities`, `communities.memberships`, `posts.posts` и `comments.comments` нужны `SELECT` и `INSERT`, для `identity.sessions` также `DELETE`, для `users.profiles` — `SELECT`, `INSERT` и `UPDATE`. Для [выхода из сообщества](../docs/specifications/0011-community-membership.md) выдай `SELECT, DELETE` на представление `communities.removable_memberships`. Прямое удаление из `communities.memberships` должно оставаться запрещённым. Запусти API с `ConnectionStrings__imageboard` для этой роли.

Продолжай выкладку после кода `0` всех фаз. Мигратор отклоняет внешние ключи между схемами модулей. Связь между членством и сообществом находится внутри схемы `communities`. Для отката приложения к версии без сообществ оставь обе таблицы и историю в базе.

Ответ ссылается на родителя внутри схемы `comments` по паре из UUID поста и комментария. При откате к версии без обсуждений сохрани `comments.comments` и `comments.goose_db_version`.

## Переход с EF и восстановление

На базе с применённой начальной EF-миграцией сначала сделай резервную копию и проверь переключение на её копии. Останови экземпляры, которые запускают EF-миграцию при старте. SQL goose проверяет колонки, ограничения `NULL`, генерацию значений, первичный ключ, collation и уникальный индекс. При совпадении он регистрирует начальную версию в истории goose и сохраняет строки и прежнюю историю EF для диагностики.

При расхождении мигратор выдаёт ненулевой код. Проверь сообщение, таблицу и обе истории версий. Исправь расхождение на копии, проверь UUID и уникальность имён, затем повтори запуск. Bootstrap, уже завершившийся в предыдущем запуске, пропускает применённые версии. Транзакционная миграция Identity откатывает свои изменения при сбое.

При частично выполненной нетранзакционной миграции сначала сверяй состояние объектов PostgreSQL с ожидаемым SQL. Восстанови согласованное состояние отдельным проверенным исправлением. Для отката приложения используй версию с совместимой схемой и отключёнными EF-миграциями. Восстановление данных выполняй из проверенной резервной копии.

## Проверки

Для локальной проверки файлов поставь goose CLI той же версии, что в [go.mod](migrator/go.mod), и запусти `./scripts/check-migrations.ps1` из корня. В CI скрипт дополнительно сверяет новые версии с целевой веткой и отклоняет изменения опубликованных файлов. Интеграционные тесты запускают этот же мигратор на Testcontainers.
