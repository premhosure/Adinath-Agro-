import { hasAuthPermission } from "./authHelpers.js";

export function canAccessAuditLogs(user) {
  if (!user) return false;
  const roles = (user.roles || []).map((r) => String(r).toLowerCase());
  if (roles.includes("owner")) return true;
  if (!roles.includes("admin")) return false;
  return hasAuthPermission(user, "audit:view");
}

export function getAuditStatusBadge(status) {
  const key = String(status || "").toUpperCase();
  if (key === "SUCCESS") return "badge-success";
  if (key === "WARNING") return "badge-warn";
  if (key === "FAILED") return "badge-danger";
  return "badge-neutral";
}

export function buildAuditQueryParams(filters) {
  const params = {
    page: filters.page || 1,
    page_size: filters.pageSize || 25,
    sort_by: filters.sortBy || "created_at",
    sort_dir: filters.sortDir || "desc",
  };
  if (filters.dateFrom) params.date_from = filters.dateFrom;
  if (filters.dateTo) params.date_to = filters.dateTo;
  if (filters.userId) params.user_id = filters.userId;
  if (filters.module) params.module = filters.module;
  if (filters.action) params.action = filters.action;
  if (filters.reference && filters.reference.trim()) params.reference = filters.reference.trim();
  if (filters.search && filters.search.trim()) params.search = filters.search.trim();
  return params;
}

export function formatAuditSnapshot(data) {
  if (!data || typeof data !== "object" || Object.keys(data).length === 0) {
    return "No snapshot recorded";
  }
  try {
    return JSON.stringify(data, null, 2);
  } catch {
    return String(data);
  }
}
