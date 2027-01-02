# 0007. Каркас Java-тестов

[DVP-61](https://sirkor.atlassian.net/browse/DVP-61) · [Решение в Confluence](https://sirkor.atlassian.net/wiki/spaces/DVP/pages/393242/DVP-61+Java-) · [Ручной режим по DVP-63](https://sirkor.atlassian.net/browse/DVP-63) · [Запуск из PR по DVP-64](https://sirkor.atlassian.net/browse/DVP-64)

## Результат

Команда тестирования может добавлять сценарии в Maven-проекты ImageBoard и запускать их отдельно от продуктовой сборки. По [DVP-208](https://sirkor.atlassian.net/browse/DVP-208) быстрые HTTP-проверки обязательны в каждом PR. Gatling запускается вручную.

## Границы

- [EndToEnd](../../tests/EndToEnd/) содержит JUnit, REST Assured и зависимости для браузерных сценариев Playwright.
- [Load](../../tests/Load/) содержит Gatling и симуляцию для диагностики.
- Изменения покрывают инфраструктуру тестирования. Продуктовые сценарии и измерение базовых показателей выполняются отдельными задачами.

## Поведение и контракты

Оба прогона запускают отдельный ASP.NET Core API на локальном порту. Быстрые проверки сверяют `GET /health/live` с [контрактом](../../contracts/openapi/health.yaml) и ожидают `404` для неизвестного маршрута. Gatling проверяет двадцать ответов `200 Healthy` и публикует HTML-отчёт. Java-проекты также запускаются с адресом отдельного тестового экземпляра.

## Приёмка

- `./scripts/test-java.ps1 -Suite Fast` выполняет обе HTTP-проверки. [Java HTTP checks](../../.github/workflows/java-http-checks.yml) публикует отчёт JUnit. [ImageBoard CI](../../.github/workflows/imageboard-ci.yml) вызывает проверку автоматически для PR, а [Run Tests](../../.github/workflows/run-tests.yml) — для групп `java` и `all`. Ошибка, пропуск Java или отсутствие выполненных тестов блокируют итог PR.
- `./scripts/test-java.ps1 -Suite Load` выполняет симуляцию и возвращает ошибку, если число успешных ответов отличается от 20. [Ручное задание](../../.github/workflows/imageboard-load.yml) публикует отчёт Gatling.
- Оба процесса API останавливаются после прогона. Команды и пути отчётов описаны рядом с исходниками тестов.
