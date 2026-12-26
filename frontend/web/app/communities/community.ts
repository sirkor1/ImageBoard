import { hasContent, isUuid } from "../api-values";

export type Community = { id: string; name: string; rules: string };
export type CommunitySummary = Pick<Community, "id" | "name">;

function isCommunityName(name: unknown): name is string {
  return hasContent(name) && !/[\r\n\v\f\u0085\u2028\u2029]/u.test(name);
}

export function validFields(name: unknown, rules: unknown): boolean {
  return isCommunityName(name) && hasContent(rules);
}

export function isCommunitySummary(value: unknown): value is CommunitySummary {
  return typeof value === "object" && value !== null &&
    "id" in value && isUuid(value.id) && "name" in value && isCommunityName(value.name);
}

export function isCommunity(value: unknown, id: string): value is Community {
  return isCommunitySummary(value) && value.id.toLowerCase() === id.toLowerCase() &&
    "rules" in value && hasContent(value.rules);
}
