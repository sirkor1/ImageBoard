"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

// Состояние живёт в редакторе с ключом владельца. Смена владельца или уход
// уничтожают ожидающий переход, а повторная проверка того же автора сохраняет его.
export function useCreatedRedirect(confirmed: boolean) {
  const router = useRouter();
  const [path, setPath] = useState<string>();
  const redirected = useRef(false);

  useEffect(() => {
    if (!confirmed || !path || redirected.current) return;
    redirected.current = true;
    router.replace(path);
  }, [confirmed, path, router]);

  return setPath;
}
