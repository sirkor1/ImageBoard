// Время факта отсчитываем от последнего ответа сервера, независимо от системных часов устройства.
let origin: number | undefined;

export function synchronizeTime(value: unknown) {
  if (typeof value !== "string") return;
  const time = Date.parse(value);
  if (!Number.isFinite(time)) return;
  origin = time - performance.now();
}

export function serverTime() {
  return new Date(origin === undefined ? Date.now() : origin + performance.now()).toISOString();
}
