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
