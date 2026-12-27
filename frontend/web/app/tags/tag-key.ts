export function tagKey(value: string) {
  const clean = value.trim().replace(/^#/, "").normalize("NFC");
  // По одной кодовой точке, чтобы избежать контекстного преобразования сигмы.
  const key = Array.from(clean, c => c === "İ" ? c : c.toLowerCase()).join("").replace(/[\s_-]+/gu, "-");
  return Array.from(key).length <= 32 && /^[\p{L}\p{Nd}]+(?:-[\p{L}\p{Nd}]+)*$/u.test(key) ? key : null;
}

export function validTags(value: unknown): value is string[] {
  return Array.isArray(value) && value.length <= 5 && new Set(value).size === value.length &&
    value.every(key => typeof key === "string" && tagKey(key) === key);
}
