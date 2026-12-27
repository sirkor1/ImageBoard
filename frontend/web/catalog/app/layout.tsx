import type { ReactNode } from "react";
import "../../app/tokens.css";
import "../../app/base.css";
import "../../components/ui/controls.css";
import "./catalog.css";

export default function CatalogLayout({ children }: { children: ReactNode }) {
  return <html lang="ru"><body>{children}</body></html>;
}
