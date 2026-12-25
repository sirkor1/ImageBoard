"use client";

import { useState, type FormEvent } from "react";

type FieldErrors = Partial<Record<"username" | "password", string[]>>;
type RegistrationProblem = { errors?: FieldErrors };

export function RegisterForm() {
  const [pending, setPending] = useState(false);
  const [createdUsername, setCreatedUsername] = useState<string>();
  const [error, setError] = useState<string>();
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});

  async function register(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const username = String(fields.get("username") ?? "");
    const password = String(fields.get("password") ?? "");
    setPending(true);
    setError(undefined);
    setFieldErrors({});

    try {
      const response = await fetch("/api/identity/accounts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });

      switch (response.status) {
        case 201:
          form.reset();
          setCreatedUsername(username);
          break;
        case 400: {
          const problem: RegistrationProblem = await response.json();
          setFieldErrors(problem.errors ?? {});
          setError("Проверьте данные регистрации.");
          break;
        }
        case 409:
          setFieldErrors({ username: ["Это имя пользователя уже занято."] });
          setError("Выберите другое имя пользователя.");
          break;
        default:
          setError("Регистрация временно недоступна. Попробуйте ещё раз.");
      }
    } catch {
      setError("Регистрация временно недоступна. Попробуйте ещё раз.");
    } finally {
      setPending(false);
    }
  }

  if (createdUsername) {
    return (
      <section role="status" className="card">
        <h1>Учётная запись создана</h1>
        <p>Ваше имя пользователя — <strong>{createdUsername}</strong>.</p>
      </section>
    );
  }

  const usernameError = fieldErrors.username?.[0];
  const passwordError = fieldErrors.password?.[0];

  return (
    <section className="card" aria-labelledby="registration-title">
      <h1 id="registration-title">Создать учётную запись</h1>
      <form method="post" onSubmit={register} aria-busy={pending}>
        <div className="field">
          <label htmlFor="username">Имя пользователя</label>
          <input
            id="username"
            name="username"
            type="text"
            autoComplete="username"
            autoCapitalize="none"
            spellCheck={false}
            required
            aria-invalid={Boolean(usernameError)}
            aria-describedby={usernameError ? "username-hint username-error" : "username-hint"}
          />
          <p id="username-hint" className="hint">От 3 до 32 латинских букв, цифр или знаков подчёркивания.</p>
          {usernameError && <p id="username-error" className="error">{usernameError}</p>}
        </div>
        <div className="field">
          <label htmlFor="password">Пароль</label>
          <input
            id="password"
            name="password"
            type="password"
            autoComplete="new-password"
            required
            aria-invalid={Boolean(passwordError)}
            aria-describedby={passwordError ? "password-hint password-error" : "password-hint"}
          />
          <p id="password-hint" className="hint">От 15 до 128 символов, включая хотя бы один непробельный.</p>
          {passwordError && <p id="password-error" className="error">{passwordError}</p>}
        </div>
        {error && <p role="alert" className="error">{error}</p>}
        <button type="submit" disabled={pending}>{pending ? "Регистрация…" : "Зарегистрироваться"}</button>
      </form>
    </section>
  );
}
