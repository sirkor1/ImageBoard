# 0007. Каркас Java-тестов

[DVP-61](https://sirkor.atlassian.net/browse/DVP-61) · [Решение в Confluence](https://sirkor.atlassian.net/wiki/spaces/DVP/pages/393242/DVP-61+Java-) · [Ручной режим по DVP-63](https://sirkor.atlassian.net/browse/DVP-63) · [Запуск из PR по DVP-64](https://sirkor.atlassian.net/browse/DVP-64)

## Результат

Команда тестирования может добавлять сценарии в Maven-проекты ImageBoard и запускать их отдельно от продуктовой сборки. На время активной разработки быстрые HTTP-проверки запускаются вручную, как и Gatling.

## Границы

- [EndToEnd](../../tests/EndToEnd/) содержит JUnit, REST Assured и зависимости для браузерных сценариев Playwright.
- [Load](../../tests/Load/) содержит Gatling и симуляцию для диагностики.
- Изменения покрывают инфраструктуру тестирования. Продуктовые сценарии и измерение базовых показателей выполняются отдельными задачами.

## Поведение и контракты

Оба прогона запускают отдельный ASP.NET Core API на локальном порту. Быстрые проверки сверяют `GET /health/live` с [контрактом](../../contracts/openapi/health.yaml) и ожидают `404` для неизвестного маршрута. Gatling проверяет двадцать ответов `200 Healthy` и публикует HTML-отчёт. Java-проекты также запускаются с адресом отдельного тестового экземпляра.

## Приёмка

- `./scripts/test-java.ps1 -Suite Fast` выполняет обе HTTP-проверки. [ImageBoard Java HTTP](../../.github/workflows/imageboard-java-http.yml) запускается по метке `run-java-http-checks` в PR или вручную из Actions и публикует отчёт JUnit. Запуск по метке виден во вкладке **Checks** этого PR. GitHub автоматически снимает метку после завершения прогона.
- `./scripts/test-java.ps1 -Suite Load` выполняет симуляцию и возвращает ошибку, если число успешных ответов отличается от 20. [Ручное задание](../../.github/workflows/imageboard-load.yml) публикует отчёт Gatling.
- Оба процесса API останавливаются после прогона. Команды и пути отчётов описаны рядом с исходниками тестов.
