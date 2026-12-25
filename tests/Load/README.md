# Нагрузочные сценарии Gatling

[HealthSimulation](src/test/java/imageboard/tests/load/HealthSimulation.java) отправляет 20 запросов к `/health/live` за 10 секунд. Прогон проверяет ответы и формирует HTML-отчёт. Это проверка подключения Gatling к API. Профили нагрузки на продуктовые сценарии добавляются по [методике тестирования](../../docs/TESTING.md#нагрузочный-эксперимент).

## Ручной прогон

На GitHub открой **Actions → ImageBoard Gatling → Run workflow**. Кнопка появляется после того, как [workflow](../../.github/workflows/imageboard-load.yml) добавлен в ветку по умолчанию. Укажи класс в поле `simulation`. Задание запускает API и Gatling на одном исполнителе и сохраняет результаты в артефакте `gatling-report`.

Локально установи JDK 21, Maven 3.9, .NET SDK 10 и PowerShell 7. Выполни из корня:

```powershell
./scripts/test-java.ps1 -Suite Load
```

## Запуск с отдельной тестовой машины

Установи JDK 21 и Maven. На машине с генератором укажи адрес согласованного изолированного API. В примере указан локальный тестовый адрес:

```powershell
$env:IMAGEBOARD_BASE_URL = 'http://127.0.0.1:5208'
mvn -B -ntp -f tests/Load/pom.xml gatling:test "-Dgatling.simulationClass=imageboard.tests.load.HealthSimulation"
```

Открой `index.html` в каталоге прогона под `tests/Load/target/gatling/`. Сохраняй с отчётом коммиты тестов и приложения, конфигурацию стенда, профиль нагрузки и параметры данных. Добавляй симуляции в [пакет Gatling](src/test/java/imageboard/tests/load/) и передавай имя нужного класса через `gatling.simulationClass`.
