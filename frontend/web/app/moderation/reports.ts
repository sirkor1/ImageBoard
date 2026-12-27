import { isUuid } from "../api-values";

export const reportUrl = "/api/moderation/reports";

export const reasons = {
  spam: "Спам",
  abuse: "Оскорбления",
  danger: "Опасный контент",
  other: "Другое",
};

export type ReportTarget = { targetType: "post" | "comment"; targetId: string };

type Report = ReportTarget & {
  id: string;
  postId: string;
  reason: keyof typeof reasons;
  status: "pending";
  createdAt: string;
};

function isReport(value: unknown): value is Report {
  if (!value || typeof value !== "object") return false;
  const item = value as Partial<Report>;
  return isUuid(item.id) && isUuid(item.postId) && isUuid(item.targetId) &&
    (item.targetType === "comment" || (item.targetType === "post" && item.targetId === item.postId)) &&
    item.status === "pending" && typeof item.reason === "string" && Object.hasOwn(reasons, item.reason) &&
    typeof item.createdAt === "string" && Number.isFinite(Date.parse(item.createdAt));
}

export function parseReports(value: unknown) {
  if (!value || typeof value !== "object" || !("items" in value) || !Array.isArray(value.items) ||
    value.items.length > 20 || !value.items.every(isReport) || !("nextCursor" in value)) return null;
  const cursor = value.nextCursor;
  if (cursor !== null && !isUuid(cursor)) return null;
  return { items: value.items, next: cursor ? `?cursor=${cursor}` : null };
}
