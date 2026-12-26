// Вкладки передают только сигнал о смене сессии или UUID изменившегося сообщества.
// Роль и права каждая вкладка запрашивает у API по своей текущей сессии.
export const accountChanges = typeof window !== "undefined" && "BroadcastChannel" in window
  ? new BroadcastChannel("imageboard.account")
  : null;
