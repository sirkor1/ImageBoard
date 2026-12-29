# DVP-163. Безопасные журналы у источника

Основания — [телеметрия](../../specifications/0010-operation-telemetry.md), [стенд](../../specifications/0025-infrastructure.md) и [решение](https://sirkor.atlassian.net/wiki/spaces/DVP/pages/3047425/DVP-163).

**Цель** — различать успех, отказ и сбой по записям API в Loki без утечки данных до отправки. Источник отвечает за текст и поля, агент за профиль и доставку. Стек — .NET 10, Go 1.26, PostgreSQL 18, Next.js 16, Collector 0.132.0 и Loki 3.5.3.

## Условия и риски

Сохраняем HTTP API, схемы БД, взаимный TLS и лимиты. Проверяем пять путей утечки или потери сигнала — автоматическая диагностика и scopes, исходная ошибка миграции, URL при недоступном API, произвольный файл на DB, потеря имени события OTLP в Loki.

## Порядок

- [x] В `tests/Integration/RequestTelemetryTests.cs` воспроизвести утечку из посторонней категории и отсутствие полей события. В `src/ServiceDefaults` ограничить категории до записи, отключить scopes и дополнить OTLP именем и номером события. Проверить `dotnet test ImageBoard.slnx --filter FullyQualifiedName~RequestTelemetryTests`.
- [x] В `tests/Integration/IdentityMigrationTests.cs` передать маркер в SQL. В `database/migrator` оставить диагностику этапа без сырой ошибки. Сверить вывод и откат транзакции. Проверить настройки PostgreSQL в AppHost и Compose.
- [x] В `frontend/web` проверить URL с маркером и сбой прокси, исключить данные запроса из журналов. Сверить ответ и вывод процесса Web.
- [x] В `infrastructure/ansible/test_monitoring.py` закрепить безопасный формат Nginx и отсутствие фильтрации в `infrastructure/monitoring/agent.yml`. Исключить неподготовленные входы DB в роли monitoring. Прогнать `sh check.sh` для Ansible и мониторинга.
- [x] Сверить три исхода создания сообщества до отправки и в локальном Loki. Обновить инструкции выпуска и отката. Проверить решение .NET, документацию и Git перед фиксацией изменений.
