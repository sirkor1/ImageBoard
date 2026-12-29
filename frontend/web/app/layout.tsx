import type { Metadata } from "next";
import type { ReactNode } from "react";
import { HeaderAccountProvider } from "./header-account";
import "./tokens.css";
import "./base.css";
import "../components/ui/controls.css";
import "./styles.css";

export const metadata: Metadata = {
  title: { default: "ImageBoard", template: "%s · ImageBoard" },
};

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <html lang="ru">
      <body><HeaderAccountProvider>{children}</HeaderAccountProvider></body>
    </html>
  );
}
