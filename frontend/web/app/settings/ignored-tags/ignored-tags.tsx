"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { Button, Field, Message } from "../../../components/ui/controls";
import { AccountLinks } from "../../guest-access";
import { usePreferences } from "../../tags/preferences";
import { tagKey } from "../../tags/tag-key";

export function IgnoredTags() {
  const preferences = usePreferences()!;
  const input = useRef<HTMLInputElement>(null);
  const [error, setError] = useState<string>();
  if (preferences.status === "guest") return <AccountLinks />;
  if (preferences.status === "loading") return <Message>Загружаем настройки…</Message>;
  if (preferences.status === "failed") return (
    <>
      <Message kind="error">Не удалось загрузить список.</Message>
      <Button variant="secondary" onClick={preferences.retry}>Попробовать ещё раз</Button>
    </>
  );

  const { keys, pending, save } = preferences;
  return (
    <>
      <form onSubmit={async event => {
        event.preventDefault();
        const key = tagKey(input.current!.value);
        if (!key) return setError("Введите тег длиной до 32 символов из букв и цифр с разделителями между ними.");
        if (keys.has(key)) return setError("Этот тег уже в списке.");
        if (await save(key, true) && input.current) {
          input.current.value = "";
          input.current.focus();
        }
      }}>
        <Field label="Добавить тег" ref={input} id="new-tag" error={error} readOnly={pending}
          required autoComplete="off" onChange={() => setError(undefined)} />
        <Button type="submit" disabled={pending}>Игнорировать в лентах</Button>
      </form>
      {keys.size === 0 ? <Message kind="empty">Список пуст.</Message> : (
        <ul className="entries">
          {Array.from(keys).sort().map(key => (
            <li className="tags" key={key}>
              <Link href={`/tags/${encodeURIComponent(key)}`}><bdi>#{key}</bdi></Link>
              <Button variant="text" disabled={pending} aria-label={`Убрать #${key}`}
                onClick={async () => {
                  if (await save(key, false)) {
                    setError(undefined);
                    input.current?.focus();
                  }
                }}>Убрать</Button>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
