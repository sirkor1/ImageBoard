"use client";

import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { ActionLink, Button } from "../components/ui/controls";
import { onSessionChange } from "./account-changes";

type Action = "ответить" | "проголосовать";
const Prompt = createContext<((action: Action) => void) | null>(null);

export function useGuestPrompt() {
  return useContext(Prompt)!;
}

export function AccountLinks({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <div className="account-links">
      <ActionLink href="/login" onNavigate={onNavigate}>Войти</ActionLink>
      <ActionLink href="/register" variant="secondary" onNavigate={onNavigate}>Зарегистрироваться</ActionLink>
    </div>
  );
}

export function GuestAccess({ children }: { children: ReactNode }) {
  const [action, setAction] = useState<Action>();
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    if (!action) return;
    const element = dialog.current!;
    element.showModal();
    const unsubscribe = onSessionChange(() => setAction(undefined));
    return () => {
      unsubscribe();
      element.close();
    };
  }, [action]);

  function close() {
    dialog.current?.close();
    setAction(undefined);
  }

  return (
    <Prompt.Provider value={setAction}>
      {children}
      {action && (
        <dialog ref={dialog} className="account-dialog" aria-labelledby="account-title" onCancel={close}>
          <h2 id="account-title">Чтобы {action}, нужен аккаунт</h2>
          <AccountLinks onNavigate={close} />
          <Button variant="text" onClick={close}>Вернуться к чтению</Button>
        </dialog>
      )}
    </Prompt.Provider>
  );
}
