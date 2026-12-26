import type { Metadata } from "next";
import { SiteHeader } from "../site-header";
import Link from "next/link";
import { RegisterForm } from "./register-form";

export const metadata: Metadata = { title: "Регистрация" };

export default function RegisterPage() {
  return (
    <>
      <SiteHeader showAccount={false} />
      <main className="registration">
        <RegisterForm />
        <p>Уже есть учётная запись? <Link href="/login">Войти</Link></p>
      </main>
    </>
  );
}
