import { hasContent, isUuid } from "../api-values";

export const reportUrl = "/api/moderation/reports";

export const reasons = {
  spam: "Спам",
  abuse: "Оскорбления",
  danger: "Опасный контент",
  other: "Другое",
};

export type ReportTarget = { targetType: "post" | "comment"; targetId: string };

export type Report = ReportTarget & {
  id: string;
  postId: string;
  reason: keyof typeof reasons;
  status: "pending";
  pendingAction?: "hide" | null;
  createdAt: string;
};

function isReport(value: unknown): value is Report {
  if (!value || typeof value !== "object") return false;
  const item = value as Partial<Report>;
  return isUuid(item.id) && isUuid(item.postId) && isUuid(item.targetId) &&
    (item.targetType === "comment" || (item.targetType === "post" && item.targetId === item.postId)) &&
    (item.pendingAction == null || item.pendingAction === "hide") &&
    item.status === "pending" && typeof item.reason === "string" && Object.hasOwn(reasons, item.reason) &&
    typeof item.createdAt === "string" && Number.isFinite(Date.parse(item.createdAt));
}

export function parseReports(value: unknown) {
  if (!value || typeof value !== "object" || !("items" in value) || !Array.isArray(value.items) ||
    value.items.length > 20 || !value.items.every(isReport) || !("nextCursor" in value)) return null;
  const cursor = value.nextCursor;
  if (cursor !== null && !isUuid(cursor)) return null;
  const scopeVersion = "scopeVersion" in value ? value.scopeVersion : undefined;
  if (scopeVersion !== undefined && !hasContent(scopeVersion)) return null;
  return { items: value.items, next: cursor ? `?cursor=${cursor}` : null, scopeVersion };
}

export type Decision = "dismiss" | "hide";
export type DecisionResult = "applied" | "invalid" | "missing" | "sessionChanged" | "unavailable" | "conflict" | "failed";

export async function decideReport(
  id: string, action: Decision, userId: string, signal: AbortSignal,
): Promise<DecisionResult> {
  try {
    const response = await fetch(`${reportUrl}/${id}/decision`, {
      method: "PUT", cache: "no-store", signal,
      headers: { "Content-Type": "application/json", "X-Expected-User-Id": userId },
      body: JSON.stringify({ action }),
    });
    if (response.status === 204) return "applied";
    if (response.status === 400) return "invalid";
    if (response.status === 401) return "sessionChanged";
    if (response.status === 403) return "missing";
    if (response.status === 404) return "unavailable";
    if (response.status === 409) {
      // Без читаемого кода нельзя исключить смену аккаунта.
      const body = await response.json().catch(() => null);
      return body?.code === "decision_conflict" ? "conflict" : "sessionChanged";
    }
  } catch {
    // Успех записи после обрыва можно проверить только повторным чтением.
  }
  return "failed";
}
