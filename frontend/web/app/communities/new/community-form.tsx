"use client";

import { Button, Field } from "../../../components/ui/controls";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { createdId } from "../../api-values";
import { validFields } from "../community";

export function CommunityForm() {
  const router = useRouter();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<"invalid" | "session" | "taken" | "failed" | "missingId">();
  const createdWithoutLink = error === "missingId";

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending || createdWithoutLink) return;

    const fields = new FormData(event.currentTarget);
    const name = String(fields.get("name") ?? "");
    const rules = String(fields.get("rules") ?? "");
    if (!validFields(name, rules)) {
      setError("invalid");
      return;
    }

    setPending(true);
    setError(undefined);
    try {
      const response = await fetch("/api/communities", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, rules }),
      });
      switch (response.status) {
        case 201: {
          const id = await createdId(response, "communities");
          if (id) {
            router.replace(`/communities/${id}`);
            return;
          }
          setError("missingId");
          break;
        }
        case 400: setError("invalid"); break;
        case 401: setError("session"); break;
        case 409: setError("taken"); break;
        default: setError("failed");
      }
    } catch {
      setError("failed");
    }
    setPending(false);
  }

  return (
    <form method="post" onSubmit={create} onInput={() => setError(undefined)} aria-busy={pending}>
      <p className="hint">Для создания сообщества нужен вход в аккаунт.</p>
      <Field label="Название" id="name" name="name" maxLength={100} required disabled={pending}
        readOnly={createdWithoutLink} aria-invalid={error === "taken"}
        aria-describedby={error === "taken" || error === "invalid" ? "community-error" : undefined}
        hint="До 100 символов. Название должно быть уникальным." />
      <Field as="textarea" label="Правила сообщества" id="rules" name="rules" rows={6} maxLength={4000}
        required disabled={pending} readOnly={createdWithoutLink}
        aria-describedby={error === "invalid" ? "community-error" : undefined}
        hint="До 4000 символов. Правила видны всем посетителям." />
      {error && (
        <p id="community-error" className="error" role="alert">
          {error === "invalid" && "Проверьте название и правила. Оба поля обязательны. Укажите название в одну строку."}
          {error === "session" && <>Чтобы создать сообщество, <Link href="/login">войдите в аккаунт</Link>.</>}
          {error === "taken" && "Это название уже занято. Выберите другое."}
          {error === "failed" && "Не удалось создать сообщество. Попробуйте ещё раз."}
          {createdWithoutLink && "Сообщество создано, но получить ссылку на него не удалось."}
        </p>
      )}
      {!createdWithoutLink && <Button type="submit" pending={pending}>{pending ? "Создаём…" : "Создать сообщество"}</Button>}
    </form>
  );
}
