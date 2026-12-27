const pattern = /^[\p{L}\p{Nd}]+(?:-[\p{L}\p{Nd}]+)*$/u;

export function tagKey(value: string) {
  const clean = value.replace(/^\p{White_Space}+|\p{White_Space}+$/gu, "").replace(/^#/, "").normalize("NFC");
  // По одной кодовой точке, чтобы избежать контекстного преобразования сигмы.
  const key = Array.from(clean, c => c === "İ" ? c : c.toLowerCase()).join("").replace(/[\p{White_Space}_-]+/gu, "-");
  return Array.from(key).length <= 32 && pattern.test(key) ? key : null;
}

// Версии Unicode на сервере и в браузере могут различаться. Ключ из API уже приведён
// к нужному регистру, а новые буквы могут оставаться не назначенными в старом браузере.
export function isTagKey(value: unknown): value is string {
  return typeof value === "string" && Array.from(value).length <= 32 &&
    /^[\p{L}\p{Nd}\p{Cn}]+(?:-[\p{L}\p{Nd}\p{Cn}]+)*$/u.test(value);
}

export function validTags(value: unknown): value is string[] {
  return Array.isArray(value) && value.length <= 5 && new Set(value).size === value.length && value.every(isTagKey);
}
