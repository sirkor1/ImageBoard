"use client";

import { useState } from "react";
import { ActionLink, Button, Field, Message } from "../../components/ui/controls";
import { Rating } from "../../components/ui/rating";
import { Initial, PostTime, PreviewLink } from "../../components/ui/reading";

const author = "Анастасия Константинова-Ветрова";
const rules = "https://github.com/sirkor1/ImageBoard/blob/feat/DVP-85-reading-design-system/frontend/web/DESIGN.md";

export default function Catalog() {
  const [state, setState] = useState<"empty" | "ready" | "pending" | "failed" | "saved">("empty");
  const [choice, setChoice] = useState<-1 | 0 | 1>(0);
  const [guestPrompt, setGuestPrompt] = useState(false);
  const pending = state === "pending";
  return (
    <main>
      <h1>Элементы «Чтения»</h1>
      <p><a href={rules}>Правила и токены в DESIGN.md</a>. Для проверки фокуса нажимай Tab.</p>
      <section>
        <h2>Действие и переход</h2>
        <p>Button выполняет действие. ActionLink открывает адрес. Оба принимают variant, кнопка также принимает pending и disabled.</p>
        <div className="row">
          <ActionLink href="#post">К посту</ActionLink>
          <ActionLink href="#discussion" variant="secondary">К обсуждению</ActionLink>
          <ActionLink href="#fields" variant="text">К полям</ActionLink>
          <Button disabled>Недоступно</Button>
          <Button pending>Сохраняем…</Button>
        </div>
      </section>
      <section id="fields">
        <h2>Поля и сообщения</h2>
        <p>Field связывает label, hint и error с id. Значение as выбирает input, select или textarea. Message различает empty, status и error.</p>
        <div className="row">
          <Message kind="empty">Пока нет записей.</Message>
          <Message>Загружаем посты…</Message>
        </div>
        <Field id="name" label="Отображаемое имя" hint="До 64 символов" defaultValue={author} />
        <Field as="select" id="place" label="Где опубликовать" defaultValue="city">
          <option value="city">Городские прогулки</option><option value="none">Без сообщества</option>
        </Field>
      </section>
      <section id="post">
        <h2>Карточка публикации</h2>
        <p>Initial получает name, PostTime — значение value в ISO 8601. PreviewLink принимает href и видимый preview.</p>
        <article>
          <div className="row">
            <Initial name={author} />{author}<PostTime value="2026-06-14T06:42:00Z" />
          </div>
          <PreviewLink href="#discussion" preview="Куда исчезает трамвай за старой мельницей? Сегодня я наконец прошла весь путь вдоль рельсов до самой реки." />
          <Rating label="Оценка поста" score={12 + choice} choice={choice} onVote={setChoice} />
        </article>
        <p>Для гостя стрелки предлагают войти. После входа повторное нажатие отменяет выбор. При отправке фокус остаётся на кнопке.</p>
        <div className="row">
          <Rating label="Оценка гостя" score={12} choice={0} onGuestVote={() => setGuestPrompt(true)} />
          {guestPrompt && <Message>Для голосования нужен аккаунт.</Message>}
          <Rating label="Оценка комментария" score={-1} choice={-1} pending onVote={setChoice} />
        </div>
      </section>
      <section id="discussion">
        <h2>Ответ и повтор</h2>
        <p>Набери ответ и отправь его. Выбери результат, чтобы проверить ожидание, отказ и повтор.</p>
        <blockquote>{author} спрашивает, открыта ли калитка у пристани. Как туда пройти со стороны парка?</blockquote>
        <form onSubmit={event => {
          event.preventDefault();
          if (!pending) setState("pending");
        }}>
          <Field as="textarea" id="reply" label="Твой ответ" rows={3} required readOnly={pending}
            hint="До 2000 символов" error={state === "empty" ? "Введи текст ответа." : undefined}
            onChange={event => setState(event.target.value.trim() ? "ready" : "empty")} />
          <Button type="submit" disabled={state === "empty"} pending={pending}>
            {pending ? "Отправляем…" : "Отправить ответ"}
          </Button>
        </form>
        {pending && <div className="row">
          <Button variant="secondary" onClick={() => setState("failed")}>Завершить с ошибкой</Button>
          <Button variant="text" onClick={() => setState("saved")}>Завершить успешно</Button>
        </div>}
        {state === "failed" && <Message kind="error">Не удалось сохранить ответ. Попробуй ещё раз.</Message>}
        {state === "saved" && <Message>Ответ добавлен.</Message>}
      </section>
    </main>
  );
}
