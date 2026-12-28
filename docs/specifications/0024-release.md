# 0024. Выпуск и откат приложения

[DVP-65](https://sirkor.atlassian.net/browse/DVP-65) · [Решение](https://sirkor.atlassian.net/wiki/spaces/DVP/pages/589847) · [План](../superpowers/plans/2026-12-28-dvp-65.md)

## Run Tests

В Actions открой [Run Tests](../../.github/workflows/run-tests.yml), выбери ветку и группу. Запуск читает только зафиксированный SHA. `all` объединяет все группы. Автоматические проверки PR и [Java по метке](../../tests/EndToEnd/README.md) сохраняются. Gatling запускается отдельно. Тесты работают на временных ресурсах без секретов окружения.

| Группа | Воспроизведение из корня | Контроль |
| --- | --- | --- |
| verify | [Сборка Release и dotnet test](../../README.md#проверки) с Go и Docker | В обоих проектах есть пройденные тесты, TRX в dotnet-results |
| sql | `./scripts/check-migrations.ps1 -BaseRef HEAD^1` | Все истории непустые, ранее принятый SQL сохранён |
| docs | `./scripts/check-docs.ps1` и `python -B -m unittest discover -s scripts/release` | Локальные ссылки и логика выпуска |
| web | [Проверки Web](../../frontend/web/README.md#автоматические-проверки) | Счётчики desktop и mobile для обычной и production сборки, журналы web-results |
| java | `./scripts/test-java.ps1 -Suite Fast` | JUnit в java-http-results |

В сводке прогона открой ссылку на артефакты и сравни числа с журналом. Для отрицательной проверки передай [проверяющему скрипту](../../scripts/release/reports.py) пустую выборку или JUnit с ошибкой. Оба прогона обязаны завершиться с ошибкой. При вызове из Create Release нельзя выбрать подмножество.

## Комплект образов

[Сборка](../../.github/actions/build-images/action.yml) выполняется в Create Release с правом packages:write у задания. В рабочей копии без локальных данных проверь сборку командой `docker build -f infrastructure/release/api.Dockerfile .`, повтори для web и migrator. [Скрипт](../../scripts/release/images.py) принимает путь репозитория в реестре, полный SHA текущего checkout и путь нового JSON. Для проверки с локальным реестром на Linux выполни в Bash из корня:

```bash
mkdir -p artifacts
docker run -d --rm -p 127.0.0.1:51565:5000 --name dvp65-registry registry:2
python3 -B scripts/release/images.py localhost:51565/dvp65 "$(git rev-parse HEAD)" artifacts/images.json
jq -r '.images[]' artifacts/images.json | xargs -n1 docker pull
```

После проверки стенда останови реестр командой `docker stop dvp65-registry`. Для каждого компонента сверяются digest, локальный ID и метка org.opencontainers.image.revision. Конфигурация подключения к БД передаётся только запущенным контейнерам. Для Web во всех сетях нужен DNS-сервис api на 8080. Значение IMAGEBOARD_API_URL одинаково при сборке и запуске, включая серверные обработчики. Сети изолированы.

## Временный стенд

После сборки с JDK 21, Maven и [Chromium](../../tests/EndToEnd/README.md) запусти из корня `python3 -B scripts/release/stand.py artifacts/images.json localhost:51565/dvp65`. Для Docker без локального JDK добавь `--container`. Maven использует отдельный кеш dvp65-maven. В Actions вместо локального реестра передаётся путь GHCR. Запуск создаёт изолированную сеть, PostgreSQL 18 и случайные пароли. Порты привязаны к loopback. После успешной миграции проверяются готовность API и HTML входа, затем два прохода [Java](../../tests/EndToEnd/README.md) на этой БД.

При отказе смотри `artifacts/stand/<sha>` и отчёт JUnit в tests/EndToEnd/target/surefire-reports. Скрипт удаляет только свой проект и его тома. При аварийном выключении исполнителя проверь имя candidate-… в журнале и выполни down -v именно для него. Не направляй этот тест на рабочее окружение.

## Create Release

Открой [Create Release](../../.github/workflows/create-release.yml) на main и выбери уровень версии. Коммит определяется событием workflow_dispatch и сохраняется даже при новых слияниях. По умолчанию создаётся только кандидат. Заметка публичная, исключи из неё секреты. Изменения берутся по первой родительской цепочке от последнего опубликованного стабильного релиза. Используй заголовки с ключом DVP и номером PR в формате `DVP-123: описание (#123)`.

База первого выпуска — v0.0.0. Выбери minor для v0.1.0, patch для v0.0.1 или major для v1.0.0. Если номер уже занят тегом или зарезервирован, выбирается следующий свободный patch. После успешного стенда атомарно создаётся служебная ветка release-candidates/vX.Y.Z на этом SHA. Защити этот префикс от удаления и перезаписи. При гонке второй запуск останавливается. Пропущенный номер не переиспользуется.

Открой артефакт candidate с SHA и номером попытки. В manifest.json сверяются версия, SHA, три полных ссылки и адреса прогона и отчётов. В notes.md находятся изменения. Храни артефакты и образы весь срок отката. На этом этапе нет финального тега и GitHub Release. Повторять весь процесс для исправления публикации нельзя.

## Migrate Up

В [каталоге](../../infrastructure/release/migrations.json) для каждого SQL фиксируются фаза и версия, имя файла, SHA-256 текста с LF и проверенный риск. Выведи значения для ревью командой `python3 -B -c "import sys; sys.path.insert(0,'scripts/release'); from schema import sources; print([(k,h,f) for k,_,h,f in sources()])"`. Не меняй опубликованные записи. Для новых файлов допустимы только expand (совместимое расширение после оценки блокировок и старой записи) или breaking (остановка для подтверждения). Метка initial закреплена за исходными 30 файлами DVP-65 для пустой БД. Проверка опасных конструкций в Up дополняет ручную оценку. SQL без явного решения, изменения старых файлов, пропуски и расхождения с goose останавливают выпуск.

Подготовь роли по [инструкции БД](../../database/README.md). На хосте в roles.env укажи для каждой фазы `IMAGEBOARD_DSN_BOOTSTRAP`, `IMAGEBOARD_DSN_IDENTITY`, `IMAGEBOARD_DSN_USERS`, `IMAGEBOARD_DSN_COMMUNITIES`, `IMAGEBOARD_DSN_POSTS`, `IMAGEBOARD_DSN_COMMENTS`, `IMAGEBOARD_DSN_VOTING`, `IMAGEBOARD_DSN_MODERATION`, `IMAGEBOARD_DSN_READING_HISTORY`. Значения имеют вид `postgres://ib_users:example@db.internal/imageboard?sslmode=verify-full`. Используй отдельные пароли и доверенный сертификат. У API собственное подключение в api.env. Никогда не загружай эти файлы в Git или артефакты.

Перед DDL журнал показывает план, влияние на старую версию и ожидающие файлы. Обычное расширение не запускает Backup Database. Для breaking останови затронутую запись, проверь восстановление отдельной копии и получи ручное согласование. Администратор размещает вне Git защищённый approval.json с полями `plan` (отпечаток из журнала для данного SHA, состояния БД и окружения), `point` (идентификатор проверенной копии), `verified: true`, `approved: true` и `expires` в UTC ISO 8601. Повтор допускается только при совпадении плана. Не передавай этот файл в репозиторий. При частичном отказе сверь объекты и историю, устрани причину, при необходимости заново подтверди изменившийся план. Автоматического Down нет.

Для смены структуры сначала расширь схему, переведи запись, перенеси и проверь данные, переключи чтение. Удаление выполняй отдельным выпуском после вывода старых экземпляров и закрытия окна отката. На изолированном стенде `python3 -B scripts/release/rehearse.py artifacts/images.json` принудительно прерывает Users, проверяет отсутствие следующих фаз, повтор с записью Identity и отсутствие CREATE у API.

## Подключение APP-01

Сейчас целевые серверы зависят от [DVP-138](https://sirkor.atlassian.net/browse/DVP-138), [DVP-145](https://sirkor.atlassian.net/browse/DVP-145) и [DVP-148](https://sirkor.atlassian.net/browse/DVP-148). До их приёмки оставляй режим candidate. Релиз не запускает Ansible, Terraform, базу или мониторинг.

1. Предоставь выделенный Linux-исполнитель на APP-01 с Docker Compose от 2.30, Python 3.12, Git, gh и доступом к DB-01 по закрытой сети. Настрой для Docker чтение приватных образов GHCR (read:packages) из локального хранилища учётных данных. Проверяй SSH-ключ хоста при настройке через VPN.
2. Ограничь группу исполнителей imageboard-release только утверждёнными workflow выпуска и отката с refs/heads/main. Метка — app-staging или app-production. Закрой доступ из PR и любых других веток. Настрой одноимённые GitHub Environments staging и production с защитой main и ручным согласованием. Доступ к Docker эквивалентен администрированию хоста.
3. Подготовь каталог `/srv/imageboard/<окружение>`, подкаталог state с постоянным хранением, файл environment.lock и [config.json по образцу](../../infrastructure/release/config.example.json). Для каждого окружения нужны отдельные проект, сеть Docker с маршрутом до БД и том для ключей Data Protection, доступный на запись UID 1654. Создай том до первой установки, закрой доступ посторонним, настрой резервирование ключей. Предоставь защищённый доступ к roles.env и api.env. Пример единственной строки api.env — `ConnectionStrings__imageboard=Host=db.internal;Database=imageboard;Username=imageboard_api;Password=example;SSL Mode=VerifyFull`.
4. Укажи в config.json внешний HTTPS-адрес /login. Настрой Nginx и TLS по DVP-145. Проверь доступ к API и Web через loopback. Установи переменную репозитория IMAGEBOARD_DEPLOY_ENABLED в true только после приёмки доступа и защиты исполнителя.
5. Все изменения инфраструктуры должны использовать ту же группу Actions `imageboard-<окружение>` с cancel-in-progress=false и удерживать эксклюзивный flock на environment.lock. Под блокировкой сверяются контрольная сумма артефакта на исполнителе, доступ к сети, тому и образам. Перед миграцией сохраняется previous.json. [Compose](../../infrastructure/release/app.yml) получает только API и Web с запретом сборки. Возможна краткая пауза. При сбое проверь state/events.jsonl и фактические образы обоих контейнеров.

Репетиция с двумя локальными комплектами выполняется командой `python3 -B scripts/release/rehearse_app.py artifacts/first.json artifacts/second.json localhost:51565/dvp65`. Скрипт создаёт отдельные порты, сеть, том и БД. Занятый порт моделирует сбой Web.

## Подтверждение и публикация

После переключения процесс ждёт до 60 секунд на каждую проверку. API должен вернуть 200 и Healthy на /health/live и /health/ready. Внешний HTTPS-адрес /login должен вернуть 200 и HTML без перенаправления. Сверяются ссылки по digest, фактические ID и состояние обоих контейнеров. Регистрации в целевом окружении нет. При сбое не публикуй версию. Сопоставь state/current.json (последняя успешная проверка), state/attempt.json и фактическое состояние в state/events.jsonl.

После успеха в state/verified/vX.Y.Z хранятся manifest.json, notes.md и verification.json. Создаётся тег на проверенном SHA, затем черновик GitHub Release. Публикация открывается только после сверки контрольных сумм двух JSON. Файл в state/published появляется после подтверждения GitHub. Защити этот архив от изменения, сохраняй его и резерв ветки на срок отката.

При отказе GitHub открой [Publish Release](../../.github/workflows/publish-release.yml) на main и укажи то же окружение и версию. Процесс повторяет только публикацию для текущего подтверждённого манифеста. Тег другого SHA, другой текст заметок или несовпадающий файл требуют разбора вручную. Не исправляй расхождение принудительным перемещением тега. Повторный запуск всего Create Release создаёт нового кандидата.
