# Java-проверки ImageBoard

Быстрые проверки используют JUnit и REST Assured. [Первый пример](src/test/java/imageboard/tests/e2e/ApiHealthTest.java) выполняет HTTP-запросы к запущенному API и сверяет живость и ответ на неизвестный маршрут.

## Запуск

Установи JDK 21, Maven 3.9, .NET SDK 10 и PowerShell 7. Из корня репозитория запусти:

```powershell
./scripts/test-java.ps1 -Suite Fast
```

Скрипт собирает API, запускает его на свободном локальном порту и останавливает по завершении. Для диагностики достаточно API без PostgreSQL.

В GitHub открой **Actions → ImageBoard CI → Run workflow**, выбери ветку и запусти workflow. Задание `Java HTTP checks` вызывает ту же команду и публикует отчёт JUnit в артефакте `java-http-results`.

Чтобы вернуть автозапуск на PR, удали условие `if` у задания `java-checks` в [ImageBoard CI](../../.github/workflows/imageboard-ci.yml).

Для проверки функций запусти отдельный экземпляр [через Aspire](../../README.md#локальный-запуск) с собственной базой, передай HTTP-адрес API и запусти Maven напрямую:

```powershell
$env:IMAGEBOARD_BASE_URL = 'http://127.0.0.1:5208'
mvn -B -ntp -f tests/EndToEnd/pom.xml test
```

## Добавление сценариев

Положи классы `*Test.java` в [пакет тестов](src/test/java/imageboard/tests/e2e/). Сверяй HTTP-проверки с [OpenAPI](../../contracts/openapi/) и создавай собственные тестовые данные для каждого сценария.

Для сценариев с Playwright используй `@Tag("browser")`. Этот набор запускается отдельно от быстрых HTTP-проверок. После добавления первого браузерного сценария запусти веб-клиент, установи Chromium и запусти браузерные тесты:

```powershell
mvn -B -ntp -f tests/EndToEnd/pom.xml org.codehaus.mojo:exec-maven-plugin:3.5.0:java "-Dexec.mainClass=com.microsoft.playwright.CLI" "-Dexec.classpathScope=test" "-Dexec.args=install chromium"
mvn -B -ntp -f tests/EndToEnd/pom.xml "-Dgroups=browser" "-DexcludedGroups=" test
```
