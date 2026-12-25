# Веб-клиент ImageBoard

Требуется Node.js 24 с npm. Команды выполняются из `frontend/web`.

```powershell
npm ci
npm run dev
```

Открой [форму регистрации](http://localhost:3000/register). Сервер Next.js пересылает запрос на API по адресу `http://localhost:5208`. Если Aspire показывает другой HTTP-адрес API, перед `npm run dev` укажи его в переменной `IMAGEBOARD_API_URL`. Для производственной сборки задай адрес перед `npm run build`.

После регистрации открой `/login` и войди. Обнови страницу, чтобы проверить восстановление сессии, затем нажми «Выйти». При запуске за HTTPS-прокси API в окружении Production выдаёт cookie с атрибутом `Secure`.

```powershell
npm run typecheck
npm run build
npx playwright install chromium
npm test
```

Playwright проверяет регистрацию и сессию в мобильном и широком окнах с подменой ответов API. Интеграционные тесты на PostgreSQL описаны в спецификациях [регистрации](../../docs/specifications/0005-account-registration.md) и [сессии](../../docs/specifications/0006-identity-session.md).
