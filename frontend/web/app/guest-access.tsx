"use client";

import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { ActionLink, Button } from "../components/ui/controls";
import { onSessionChange } from "./account-changes";

type PromptRequest = { action: "ответить" | "проголосовать"; triggerId?: string };
const Prompt = createContext<((request: PromptRequest) => void) | null>(null);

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
  const [request, setRequest] = useState<PromptRequest>();
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    if (!request) return;
    const element = dialog.current!;
    element.showModal();
    const unsubscribe = onSessionChange(() => setRequest(undefined));
    return () => {
      unsubscribe();
      element.close();
    };
  }, [request]);

  function close() {
    dialog.current?.close();
    // При возвращении во вкладку список мог заменить исходную кнопку новым элементом.
    if (request?.triggerId) document.getElementById(request.triggerId)?.focus();
    setRequest(undefined);
  }

  return (
    <Prompt.Provider value={setRequest}>
      {children}
      {request && (
        <dialog ref={dialog} className="account-dialog" aria-labelledby="account-title" onCancel={close}>
          <h2 id="account-title">Чтобы {request.action}, нужен аккаунт</h2>
          <AccountLinks onNavigate={close} />
          <Button variant="text" onClick={close}>Вернуться к чтению</Button>
        </dialog>
      )}
    </Prompt.Provider>
  );
}
