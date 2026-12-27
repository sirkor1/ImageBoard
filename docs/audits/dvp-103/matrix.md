# DVP-103. Контроль функций

[Заключение](README.md) · [Исходные 42 строки](../dvp-86/matrix.md) · [Снимки по областям](screens.md)

В каждой строке проверен указанный результат на Windows с Chromium. **М** означает пройденные тесты Playwright с управляемыми ответами в desktop и mobile. **+ API** означает, что основной путь строки дополнительно пройден через AppHost. Отказы, задержки, скрытие постов, обрывы и необычные ответы воспроизведены подменой. Колонки исходной матрицы содержат дополнительные варианты ручного исследования. Здесь приведён фактический охват, без утверждения о ручном повторе всех комбинаций. Ограничения D1–D3 и F1 разобраны в [аудите](audit.md).

| Код | Наблюдаемый результат | Пройдено | Проверка |
| --- | --- | --- | --- |
| H1 | Все 8 маршрутов, состав ссылок, Tab и видимый фокус | М + API | [design](../../../frontend/web/tests/design.spec.ts) |
| H2 | Переход с корня на регистрацию, затем на вход | М + API | [design](../../../frontend/web/tests/design.spec.ts), [session](../../../frontend/web/tests/session.spec.ts) |
| R1 | Пустые поля, ожидание, блокировка повторной отправки | М + API | [register](../../../frontend/web/tests/register.spec.ts) |
| R2 | 400, 409, фокус на первом ошибочном поле, обрыв и ручной повтор | М | [register](../../../frontend/web/tests/register.spec.ts) |
| R3 | 201, 32 широких символа, переход ко входу без пароля в разметке | М + API | [register](../../../frontend/web/tests/register.spec.ts) |
| S1 | Отложенный GET, 500, повтор с 401, запрет отправки пустой формы | М | [session](../../../frontend/web/tests/session.spec.ts) |
| S2 | Неверный пароль, 429, новая попытка и успешный вход | М + API | [session](../../../frontend/web/tests/session.spec.ts) |
| S3 | Восстановление сессии, ссылки на автора, создание поста и сообщества | М + API | [session](../../../frontend/web/tests/session.spec.ts), [profile](../../../frontend/web/tests/profile.spec.ts) |
| S4 | Выход, обновление, 500 и повтор с 401. D3 отдельно | М + API | [session](../../../frontend/web/tests/session.spec.ts) |
| L1 | Пустая выдача, сбой первой страницы, отказ и повтор | М | [feed](../../../frontend/web/tests/feed.spec.ts) |
| L2 | Оба вида записей, автор, сообщество, длинное и пустое начало | М + API | [feed](../../../frontend/web/tests/feed.spec.ts), [profile](../../../frontend/web/tests/profile.spec.ts) |
| L3 | Курсор, блокировка повтора и фокус на первом новом элементе | М + API | [feed](../../../frontend/web/tests/feed.spec.ts) |
| L4 | Сбой продолжения, повтор, неверный курсор и запрет чтения | М | [feed](../../../frontend/web/tests/feed.spec.ts) |
| L5 | Глубина и фокус при возврате из поста, профиля и сообщества. Скрытый пост исчезает | М + API | [feed](../../../frontend/web/tests/feed.spec.ts) |
| U1 | Гость и второй пользователь без редактора, ошибки сессии, отсутствие профиля | М + API | [profile](../../../frontend/web/tests/profile.spec.ts) |
| U2 | Сохранение, обновление и видимость публичных данных | М + API | [profile](../../../frontend/web/tests/profile.spec.ts) |
| U3 | Отказы 400, 401, 403, 500, сохранность правок и повтор владельцем. D2 отдельно | М | [profile](../../../frontend/web/tests/profile.spec.ts) |
| U4 | Независимый сбой списка, пустой профиль, обе разновидности записей | М + API | [profile](../../../frontend/web/tests/profile.spec.ts), [feed](../../../frontend/web/tests/feed.spec.ts) |
| U5 | Точное время, продолжение после ошибки, фокус на конце списка и возврат | М | [profile](../../../frontend/web/tests/profile.spec.ts) |
| C1 | Из аккаунта в форму. Поля и правила доступны с клавиатуры | М + API | [communities](../../../frontend/web/tests/communities.spec.ts) |
| C2 | Одна запись при двойном действии, открывается публичный адрес | М + API | [communities](../../../frontend/web/tests/communities.spec.ts) |
| C3 | Валидация, занятое название, доступное описание ошибки и сохранение ввода. D1 отдельно | М | [communities](../../../frontend/web/tests/communities.spec.ts) |
| C4 | Неполный 201, восстановление из Location и отсутствие повторной записи | М | [communities](../../../frontend/web/tests/communities.spec.ts) |
| C5 | Правила как текст, неизвестный адрес и повтор при сбое | М + API | [communities](../../../frontend/web/tests/communities.spec.ts) |
| C6 | Гость, владелец, участник и посторонний, право публикации и ограничение выхода | М + API | [membership](../../../frontend/web/tests/membership.spec.ts) |
| C7 | Вступление и выход, быстрые действия, смена сессии в соседней вкладке | М + API | [membership](../../../frontend/web/tests/membership.spec.ts) |
| C8 | Неизвестный результат и повтор только чтения, исчезнувшее сообщество | М | [membership](../../../frontend/web/tests/membership.spec.ts) |
| P1 | Вход для гостя, пустая выдача, сбой чтения и повтор проверки сессии | М | [posts](../../../frontend/web/tests/posts.spec.ts) |
| P2 | Явный выбор, ссылка с полным названием, правила и недоступное место | М + API | [posts](../../../frontend/web/tests/posts.spec.ts), [feed](../../../frontend/web/tests/feed.spec.ts) |
| P3 | Потеря членства, сохранение для того же автора, смена аккаунта и невидимые символы | М + API | [posts](../../../frontend/web/tests/posts.spec.ts) |
| P4 | Один POST, два способа публикации, переход по ID либо Location | М + API | [posts](../../../frontend/web/tests/posts.spec.ts) |
| P5 | 400, 401, 403, 500 и неполный 201, без автоматического повторения записи | М | [posts](../../../frontend/web/tests/posts.spec.ts) |
| T1 | Публичный пост, время, автор, отсутствие сообщества, RTL и длинное слово | М + API | [posts](../../../frontend/web/tests/posts.spec.ts) |
| T2 | Нет лишнего чтения при возврате во вкладку. Отказ, посторонний ID и запоздалый GET | М | [posts](../../../frontend/web/tests/posts.spec.ts), [comments](../../../frontend/web/tests/comments.spec.ts) |
| T3 | Гость видит обсуждение и вход, подписанное поле доступно автору | М + API | [comments](../../../frontend/web/tests/comments.spec.ts) |
| T4 | Отказ скрывает содержимое, сбой чтения позволяет повтор | М | [comments](../../../frontend/web/tests/comments.spec.ts) |
| T5 | Выбор адресата, отмена сохраняет текст, переход к родителю, фокус поля | М + API | [comments](../../../frontend/web/tests/comments.spec.ts) |
| T6 | 201, заголовок автора, один экземпляр, точное время, доступ по Location. F1 отдельно | М + API | [comments](../../../frontend/web/tests/comments.spec.ts) |
| T7 | Обрыв тела, неподходящий Location и конкурирующий GET | М | [comments](../../../frontend/web/tests/comments.spec.ts) |
| T8 | Потеря доступа, родителя и связи, защита от повторной записи | М | [comments](../../../frontend/web/tests/comments.spec.ts) |
| T9 | Смена аккаунта, 409, выделение и сохранность ввода в той же сессии | М + API | [comments](../../../frontend/web/tests/comments.spec.ts) |
| T10 | Виртуализация, фокус на ответе и родителе, рост строк при 125%, отсутствие перекрытия | М + API | [comments](../../../frontend/web/tests/comments.spec.ts) |
