# Java-проверки ImageBoard

Быстрые проверки используют JUnit и REST Assured. [Первый пример](src/test/java/imageboard/tests/e2e/ApiHealthTest.java) выполняет HTTP-запросы к запущенному API и сверяет живость и ответ на неизвестный маршрут.

## Запуск

Установи JDK 21, Maven 3.9, .NET SDK 10 и PowerShell 7. Из корня репозитория запусти:

```powershell
./scripts/test-java.ps1 -Suite Fast
```

Скрипт собирает API, запускает его на свободном локальном порту и ждёт `200 Healthy` от `/health/live` перед запуском Maven. По завершении процесс останавливается. Текст системного журнала для старта не используется. Для диагностики достаточно API без PostgreSQL.

В открытом PR добавь метку `run-java-http-checks` в разделе **Labels**. Результат `Java HTTP checks` появится во вкладке **Checks** для текущего коммита PR. GitHub снимет метку после завершения прогона. Для повторного запуска или проверки нового коммита добавь её снова.

Для запуска на выбранной ветке открой **Actions → ImageBoard Java HTTP → Run workflow**. Оба способа используют тот же скрипт и публикуют отчёт JUnit в артефакте `java-http-results` на странице прогона.

Чтобы вернуть автозапуск на PR, в [ImageBoard Java HTTP](../../.github/workflows/imageboard-java-http.yml) задай `types: [opened, synchronize, reopened]` и удали условие `if` у задания `java-request`. Вместе с запуском по метке убери [workflow снятия метки](../../.github/workflows/imageboard-java-http-label.yml).

Для проверки функций запусти отдельный экземпляр [через Aspire](../../README.md#локальный-запуск) с собственной базой, передай HTTP-адрес API и запусти Maven напрямую:

```powershell
$env:IMAGEBOARD_BASE_URL = 'http://127.0.0.1:5208'
mvn -B -ntp -f tests/EndToEnd/pom.xml test
```

## Добавление сценариев

Положи классы `*Test.java` в [пакет тестов](src/test/java/imageboard/tests/e2e/). Сверяй HTTP-проверки с [OpenAPI](../../contracts/openapi/) и создавай собственные тестовые данные для каждого сценария.

Для сценариев с Playwright используй `@Tag("browser")`. Этот набор запускается отдельно от быстрых HTTP-проверок. [AccountBrowserTest](src/test/java/imageboard/tests/e2e/AccountBrowserTest.java) выполняет два прохода регистрации, входа, проверки сессии после обновления и выхода. Каждый проход создаёт новую синтетическую запись. Применяй только на отдельной тестовой БД. [Стенд кандидата](../../docs/specifications/0024-release.md) создаёт её автоматически. Для ручной проверки подними Aspire и укажи адрес ресурса web, затем установи Chromium и запусти набор.

```powershell
$env:IMAGEBOARD_WEB_URL = 'http://127.0.0.1:3100'
mvn -B -ntp -f tests/EndToEnd/pom.xml org.codehaus.mojo:exec-maven-plugin:3.5.0:java "-Dexec.mainClass=com.microsoft.playwright.CLI" "-Dexec.classpathScope=test" "-Dexec.args=install chromium"
mvn -B -ntp -f tests/EndToEnd/pom.xml "-Dgroups=browser" "-DexcludedGroups=" test
```
