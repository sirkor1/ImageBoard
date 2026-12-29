export function register() {
  if (process.env.NEXT_RUNTIME !== "nodejs") return;

  // Next.js 16.5 пишет адрес с query напрямую в console.error, затем повторяет
  // ту же ошибку в роутере. Настройки logging не управляют этими двумя вызовами.
  const reported = new WeakSet<Error>();
  const write = console.error;
  console.error = (...args: unknown[]) => {
    const [message, error] = args;
    if (typeof message === "string" && message.startsWith("Failed to proxy ")) {
      if (error instanceof Error) reported.add(error);
      write("WebProxyFailed");
      return;
    }
    if (message instanceof Error && reported.has(message)) return;
    write(...args);
  };
}
