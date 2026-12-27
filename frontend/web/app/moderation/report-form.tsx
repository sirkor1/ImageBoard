"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Button, Field, Message } from "../../components/ui/controls";
import { invalidateSession } from "../account-changes";
import { isUuid } from "../api-values";
import { readSession } from "../use-session";
import { reasons, reportUrl, type ReportTarget } from "./reports";

const Report = createContext<((target: ReportTarget) => void) | null>(null);
const unconfirmed = "Не удалось подтвердить отправку. Попробуй ещё раз. Повтор не создаст вторую жалобу.";

export function ReportButton(target: ReportTarget) {
  const open = useContext(Report);
  if (!open) return null;
  return (
    <Button variant="text" aria-haspopup="dialog" onClick={() => open(target)}
      aria-label={target.targetType === "post" ? "Пожаловаться на пост" : "Пожаловаться на комментарий"}>
      Пожаловаться
    </Button>
  );
}

// Единственная форма живёт за пределами виртуальных строк и только до смены сессии.
export function ReportProvider({ userId, children }: { userId?: string; children: ReactNode }) {
  const [target, setTarget] = useState<ReportTarget | null>(null);
  const [error, setError] = useState("");
  const open = useCallback((target: ReportTarget) => {
    setTarget(target);
    setError("");
  }, []);
  if (!userId && target) setTarget(null);

  function sessionChanged(status: number) {
    setTarget(null);
    setError(status === 409 ? "Аккаунт изменился. Жалоба не отправлена." : "Сессия завершена. Войди снова, чтобы отправить жалобу.");
    invalidateSession();
  }

  return (
    <Report.Provider value={userId ? open : null}>
      {error && <Message kind="error">{error}</Message>}
      {children}
      {target && userId && <ReportDialog key={userId} target={target} userId={userId}
        close={() => setTarget(null)} sessionChanged={sessionChanged} />}
    </Report.Provider>
  );
}

function ReportDialog({ target, userId, close, sessionChanged }: {
  target: ReportTarget;
  userId: string;
  close: () => void;
  sessionChanged: (status: number) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const active = useRef<AbortController | null>(null);
  const [checking, setChecking] = useState(false);
  const [reason, setReason] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [unavailable, setUnavailable] = useState(false);
  const [receipt, setReceipt] = useState("");

  useEffect(() => {
    const element = dialog.current!;
    let verification: AbortController | undefined;
    // Вкладка могла пропустить уведомление о смене аккаунта.
    function verifySession() {
      verification?.abort();
      setChecking(true);
      if (document.visibilityState !== "visible") return;
      const request = new AbortController();
      verification = request;
      void readSession(request.signal).then(session => {
        if (request.signal.aborted) return;
        if (!session || session === "failed" || session.userId !== userId) return invalidateSession();
        setChecking(false);
      });
    }

    element.showModal();
    document.addEventListener("visibilitychange", verifySession);
    return () => {
      document.removeEventListener("visibilitychange", verifySession);
      verification?.abort();
      active.current?.abort();
      element.close();
    };
  }, [userId]);

  function dismiss() {
    dialog.current?.close();
    close();
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (active.current || checking) return;
    const request = new AbortController();
    active.current = request;
    setPending(true);
    setError("");
    try {
      const response = await fetch(reportUrl, {
        method: "POST", cache: "no-store", signal: request.signal,
        headers: { "Content-Type": "application/json", "X-Expected-User-Id": userId },
        body: JSON.stringify({ ...target, reason }),
      });
      if (request.signal.aborted) return;
      if (response.status === 401 || response.status === 409) return sessionChanged(response.status);
      if (response.status === 403 || response.status === 404) return setUnavailable(true);
      if (response.status === 400) return setError("Проверь причину жалобы.");
      if (response.status === 201 || response.status === 200) {
        const body = await response.json();
        if (request.signal.aborted) return;
        if (isUuid(body?.id)) {
          const message = response.status === 201 ? "Жалоба отправлена." : "Жалоба уже отправлена. Сохранена первая причина.";
          return setReceipt(`${message} Номер жалобы — ${body.id}`);
        }
      }
      setError(unconfirmed);
    } catch {
      if (!request.signal.aborted) setError(unconfirmed);
    } finally {
      active.current = null;
      if (!request.signal.aborted) setPending(false);
    }
  }

  return (
    <dialog className="report-dialog" aria-labelledby="report-title" ref={dialog} onCancel={dismiss}>
      <h2 id="report-title">{target.targetType === "post" ? "Жалоба на пост" : "Жалоба на комментарий"}</h2>
      {checking ? (
        <>
          <Message>Проверяем сессию…</Message>
          <Button onClick={dismiss}>Закрыть</Button>
        </>
      ) : receipt || unavailable ? (
        <>
          {receipt ? <Message>{receipt}</Message> : <Message kind="error">Пост или комментарий больше недоступен.</Message>}
          <Button ref={button => button?.focus()} onClick={dismiss}>Закрыть</Button>
        </>
      ) : (
        <form method="post" onSubmit={submit} aria-busy={pending}>
          <Field as="select" id="report-reason" name="reason" label="Причина жалобы" value={reason}
            required disabled={pending} onChange={event => { setReason(event.currentTarget.value); setError(""); }}
            hint="Модератор получит жалобу. Материал останется виден.">
            <option value="" disabled>Выбери причину</option>
            {Object.entries(reasons).map(([key, title]) => <option key={key} value={key}>{title}</option>)}
          </Field>
          {error && <Message kind="error">{error}</Message>}
          <div className="field-footer">
            <Button type="submit" pending={pending}>{pending ? "Отправляем…" : "Отправить жалобу"}</Button>
            <Button variant="text" onClick={dismiss}>{pending ? "Закрыть" : "Отмена"}</Button>
          </div>
        </form>
      )}
    </dialog>
  );
}
