export type Community = { id: string; name: string; rules: string };

function isCommunityId(value: unknown): value is string {
  return typeof value === "string" && /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(value);
}

function hasContent(value: unknown): value is string {
  return typeof value === "string" && !/[\0\uFFFE]/u.test(value) && /[^\p{White_Space}\p{Cc}\p{Cf}]/u.test(value);
}

export function validFields(name: unknown, rules: unknown): boolean {
  return hasContent(name) && !/[\r\n\v\f\u0085\u2028\u2029]/u.test(name) && hasContent(rules);
}

export function isCommunity(value: unknown, id: string): value is Community {
  return typeof value === "object" && value !== null &&
    "id" in value && isCommunityId(value.id) && value.id.toLowerCase() === id.toLowerCase() &&
    "name" in value && "rules" in value && validFields(value.name, value.rules);
}

export async function createdCommunityId(response: Response): Promise<string | undefined> {
  const body = await response.json().catch(() => null);
  if (isCommunityId(body?.id)) return body.id;

  // При обрыве тела после 201 берём только UUID из Location. Переход остаётся внутри сайта.
  const location = response.headers.get("Location");
  if (!location) return;
  const url = URL.parse(location, response.url);
  const id = url?.pathname.match(/^\/api\/communities\/([^/]+)\/?$/)?.[1];
  return isCommunityId(id) ? id : undefined;
}
