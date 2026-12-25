# Веб-клиент ImageBoard

Требуется Node.js 24 с npm. Команды выполняются из `frontend/web`.

```powershell
npm ci
npm run dev
```

Открой [форму регистрации](http://localhost:3000/register). Сервер Next.js пересылает запрос на API по адресу `http://localhost:5208`. Если Aspire показывает другой HTTP-адрес API, перед `npm run dev` укажи его в переменной `IMAGEBOARD_API_URL`. Для производственной сборки задай адрес перед `npm run build`.

После регистрации открой `/login` и войди. Обнови страницу, чтобы проверить восстановление сессии, затем нажми «Выйти». При запуске за HTTPS-прокси API в окружении Production выдаёт cookie с атрибутом `Secure`.

После входа нажми на имя пользователя. На странице профиля измени отображаемое имя и описание, сохрани и обнови страницу. Ту же ссылку можно открыть без входа.

Чтобы создать сообщество, после входа выбери «Создать сообщество» на странице `/login`. Заполни название и правила на `/communities/new`. После отправки откроется `/communities/{id}`. Открой этот адрес в приватном окне и проверь текст правил. Попытка повторить создание с тем же названием должна показать ошибку и сохранить введённые данные.

```powershell
npm run typecheck
npm run build
npx playwright install chromium
npm test
```

Playwright проверяет регистрацию, сессию, профиль и сообщества в мобильном и широком окнах с подменой ответов API. Интеграционные тесты на PostgreSQL описаны в спецификациях [регистрации](../../docs/specifications/0005-account-registration.md), [сессии](../../docs/specifications/0006-identity-session.md), [профиля](../../docs/specifications/0008-user-profile.md) и [сообщества](../../docs/specifications/0009-communities.md).
