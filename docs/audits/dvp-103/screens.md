# DVP-103. Сравнение интерфейса

[Отчёт](README.md) · [Первоначальный аудит DVP-86](../dvp-86/screens.md) · [Выбранная концепция](../../prototypes/dvp-88/README.md) · [Воспроизведение](../../../frontend/web/README.md#визуальные-проверки)

На обеих сторонах один набор [синтетических данных](../../../frontend/web/visual/screens.spec.ts) и production-сборка. Кадры «до» сняты в `1b5eafd` перед началом DVP-94, когда базовые токены и каталог уже существовали. Для сравнения с приложением до появления токенов см. исходный аудит. «После» открывает соответствующий эталон напрямую. Поля пароля пусты.

| Экран | 412 × 839 | 1280 × 720 | Что сверять |
| --- | --- | --- | --- |
| Шапка и «Свежее» | [до](before/feed-mobile.png) · [после](../../../frontend/web/visual/screens/mobile/feed.png) | [до](before/feed-desktop.png) · [после](../../../frontend/web/visual/screens/desktop/feed.png) | Два вида постов, название раздела и действие без второй остановки Tab на превью. |
| Регистрация и короткая шапка | [до](before/register-mobile.png) · [после](../../../frontend/web/visual/screens/mobile/register.png) | [до](before/register-desktop.png) · [после](../../../frontend/web/visual/screens/desktop/register.png) | Связанные поля, короткие подсказки и ссылка на вход. |
| Вход | [до](before/login-mobile.png) · [после](../../../frontend/web/visual/screens/mobile/login.png) | [до](before/login-desktop.png) · [после](../../../frontend/web/visual/screens/desktop/login.png) | Пустые поля, нет действующей сессии. |
| Аккаунт | [до](before/account-mobile.png) · [после](../../../frontend/web/visual/screens/mobile/account.png) | [до](before/account-desktop.png) · [после](../../../frontend/web/visual/screens/desktop/account.png) | Ссылка на автора, основное и вторичное действие, текстовая кнопка выхода. |
| Профиль | [до](before/profile-mobile.png) · [после](../../../frontend/web/visual/screens/mobile/profile.png) | [до](before/profile-desktop.png) · [после](../../../frontend/web/visual/screens/desktop/profile.png) | Длинное имя, два поста и редактор владельца. Ссылки постов остаются перед метаданными, как в исходном порядке Tab. |
| Создание сообщества | [до](before/create-mobile.png) · [после](../../../frontend/web/visual/screens/mobile/create.png) | [до](before/create-desktop.png) · [после](../../../frontend/web/visual/screens/desktop/create.png) | Предупреждение о входе перед заполнением. |
| Участие | [до](before/community-mobile.png) · [после](../../../frontend/web/visual/screens/mobile/community.png) | [до](before/community-desktop.png) · [после](../../../frontend/web/visual/screens/desktop/community.png) | Две строки правил и действия участника. |
| Публикация | [до](before/compose-mobile.png) · [после](../../../frontend/web/visual/screens/mobile/compose.png) | [до](before/compose-desktop.png) · [после](../../../frontend/web/visual/screens/desktop/compose.png) | Полное место у ссылки правил, подпись, фокус и счётчик. |
| Чтение | [до](before/post-mobile.png) · [после](../../../frontend/web/visual/screens/mobile/post.png) | [до](before/post-desktop.png) · [после](../../../frontend/web/visual/screens/desktop/post.png) | Полный текст, автор, время и обсуждение. |
| Ответ | [до](before/reply-mobile.png) · [после](../../../frontend/web/visual/screens/mobile/reply.png) | [до](before/reply-desktop.png) · [после](../../../frontend/web/visual/screens/desktop/reply.png) | Отступ ограничен одним уровнем. У адресата видны ссылка и отмена. Форма живёт вне строки. |

Дополнительные состояния новой версии в [матрице визуальных проверок](../../../frontend/web/README.md#визуальные-проверки) — пустая выдача, невидимое содержимое поля с отказом публикации и длинный пост без сообщества. Итого 26 эталонов. Оба размера охватывают все восемь областей переноса.

## Проверка чувствительности

В DVP-102 перед снимком `feed` через временный стиль изменили только `--action` с `#00644f` на `#a32149`. Обе проверки обнаружили изменение знака, ссылок, инициалов и кнопки. В исходниках и эталонах подмены нет.

| Окно | Эталон на момент проверки | Контрольное изменение | Разница |
| --- | --- | --- | --- |
| desktop | [Ожидание](control/desktop-expected.png) | [Факт](control/desktop-actual.png) | [10 527 пикселей](control/desktop-diff.png) |
| mobile | [Ожидание](control/mobile-expected.png) | [Факт](control/mobile-actual.png) | [10 292 пикселя](control/mobile-diff.png) |

До подмены выполнены две чистые серии 26/26, после возврата ещё одна 26/26. Во время приёмки просмотрены десять различий для `register`, `create`, `profile`, `compose` и `invalid`. Приняты изменённые подсказки, предупреждение о входе, выравнивание ссылки входа, полное название в ссылке и пояснение для пробелов. Остальные 16 файлов сохранены без обновления.
