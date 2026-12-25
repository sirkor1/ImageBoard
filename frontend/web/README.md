# Веб-клиент ImageBoard

Требуется Node.js 24 с npm. Команды выполняются из `frontend/web`.

```powershell
npm ci
npm run dev
```

Открой [форму регистрации](http://localhost:3000/register). Сервер Next.js пересылает запрос на API по адресу `http://localhost:5208`. Если Aspire показывает другой HTTP-адрес API, перед `npm run dev` укажи его в переменной `IMAGEBOARD_API_URL`. Для производственной сборки задай адрес перед `npm run build`.

```powershell
npm run typecheck
npm run build
npx playwright install chromium
npm test
```

Playwright проверяет форму в мобильном и широком окнах. Ответы регистрации в этих тестах подменяются. Интеграционные тесты API на PostgreSQL описаны в [спецификации регистрации](../../docs/specifications/0005-account-registration.md).
