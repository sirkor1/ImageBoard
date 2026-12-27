import type { Metadata } from "next";
import { SiteHeader } from "../site-header";
import { RegisterForm } from "./register-form";

export const metadata: Metadata = { title: "Регистрация" };

export default function RegisterPage() {
  return (
    <>
      <SiteHeader showAccount={false} />
      <main className="registration">
        <RegisterForm />
      </main>
    </>
  );
}
