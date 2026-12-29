"use client";

import Link from "next/link";
import { createContext, useContext, useLayoutEffect, useState, type ReactNode } from "react";

const SignedIn = createContext(false);
const SetSignedIn = createContext<(value: boolean) => void>(() => {});

export function HeaderAccountProvider({ children }: { children: ReactNode }) {
  const [signedIn, setSignedIn] = useState(false);
  return (
    <SetSignedIn.Provider value={setSignedIn}>
      <SignedIn.Provider value={signedIn}>{children}</SignedIn.Provider>
    </SetSignedIn.Provider>
  );
}

// Подпись принадлежит открытой странице. При уходе сбрасываем её до показа следующей.
export function useHeaderAccount(signedIn: boolean) {
  const setSignedIn = useContext(SetSignedIn);
  useLayoutEffect(() => {
    if (!signedIn) return;
    setSignedIn(true);
    return () => setSignedIn(false);
  }, [setSignedIn, signedIn]);
}

export function HeaderAccountLink() {
  const signedIn = useContext(SignedIn);
  return <Link className="account-link" href="/login">{signedIn ? "Мой аккаунт" : "Войти"}</Link>;
}
