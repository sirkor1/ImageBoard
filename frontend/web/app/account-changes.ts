// Вкладки передают только сигнал о смене сессии или UUID изменившегося сообщества.
// Роль и права каждая вкладка запрашивает у API по своей текущей сессии.
export const accountChanges = typeof window !== "undefined" && "BroadcastChannel" in window
  ? new BroadcastChannel("imageboard.account")
  : null;

// BroadcastChannel не возвращает сообщение отправителю и доступен не во всех браузерах.
// Если запрос обнаружил смену сессии, сразу сбрасываем персональные данные в своей вкладке.
const localSession = new EventTarget();

export function invalidateSession() {
  localSession.dispatchEvent(new Event("change"));
}

export function onSessionChange(refresh: () => void) {
  function changed(event: MessageEvent) {
    if (event.data === "session") refresh();
  }
  localSession.addEventListener("change", refresh);
  accountChanges?.addEventListener("message", changed);
  return () => {
    localSession.removeEventListener("change", refresh);
    accountChanges?.removeEventListener("message", changed);
  };
}
