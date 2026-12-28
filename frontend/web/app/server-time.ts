// Время факта отсчитываем от последнего ответа сервера, независимо от системных часов устройства.
let origin: number | undefined;

export function synchronizeTime(value: unknown) {
  if (typeof value !== "string") return false;
  const time = Date.parse(value);
  if (!Number.isFinite(time)) return false;
  origin = time - performance.now();
  return true;
}

export function serverTime(tick: number) {
  return new Date(origin === undefined ? Date.now() : origin + tick).toISOString();
}
