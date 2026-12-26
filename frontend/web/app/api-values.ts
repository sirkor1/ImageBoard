export function isUuid(value: unknown): value is string {
  return typeof value === "string" && /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(value);
}

export function hasContent(value: unknown): value is string {
  return typeof value === "string" && !/[\0\uFFFE]/u.test(value) && /[^\p{White_Space}\p{Cc}\p{Cf}]/u.test(value);
}

export async function createdId(response: Response, resource: "communities" | "posts"): Promise<string | undefined> {
  const body = await response.json().catch(() => null);
  if (isUuid(body?.id)) return body.id;

  // При обрыве тела после 201 берём только UUID из Location. Переход остаётся внутри сайта.
  const location = response.headers.get("Location");
  if (!location) return;
  const url = URL.parse(location, response.url);
  const match = url?.pathname.match(/^\/api\/([^/]+)\/([^/]+)\/?$/);
  return match && match[1] === resource && isUuid(match[2]) ? match[2] : undefined;
}
