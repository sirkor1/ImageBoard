import type { Metadata } from "next";
import Link from "next/link";
import { RegisterForm } from "./register-form";

export const metadata: Metadata = { title: "Регистрация" };

export default function RegisterPage() {
  return (
    <>
      <header className="site-header">ImageBoard</header>
      <main className="registration">
        <RegisterForm />
        <p>Уже есть учётная запись? <Link href="/login">Войти</Link></p>
      </main>
    </>
  );
}
