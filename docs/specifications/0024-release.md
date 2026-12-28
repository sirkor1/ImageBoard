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
