import { formatCurrency } from "./formatters.js";

export function formatSignedBalance(amount, balanceType = "NIL") {
  const formatted = formatCurrency(amount);
  const type = String(balanceType || "NIL").toUpperCase();
  if (type === "DR" || type === "CR") {
    return `${formatted} ${type}`;
  }
  return formatted;
}

export function getAgeingBadgeClass(bucket) {
  switch (String(bucket || "").toUpperCase()) {
    case "CURRENT":
      return "badge-info";
    case "DAYS_1_30":
      return "badge-warn";
    case "DAYS_31_60":
    case "DAYS_61_90":
    case "DAYS_90_PLUS":
      return "badge-danger";
    default:
      return "badge-neutral";
  }
}

export function buildLedgerOverviewQueryParams({
  asOfDate = "",
  fySelection = "",
  availableFys = [],
  search = "",
  category = "",
  statusFilter = "all",
  balanceFilter = "all",
  sortBy = "net_balance",
  sortDir = "desc",
  page,
  pageSize,
} = {}) {
  const params = {
    search: search?.trim() || undefined,
    category: category || undefined,
    status_filter: statusFilter || "all",
    balance_filter: balanceFilter || "all",
    sort_by: sortBy || "net_balance",
    sort_dir: sortDir || "desc",
  };
  if (page !== undefined) params.page = page;
  if (pageSize !== undefined) params.page_size = pageSize;

  if (asOfDate) {
    params.as_of_date = asOfDate;
  } else if (fySelection && fySelection !== "CUSTOM") {
    const matched = availableFys.find(
      (f) => f.id === fySelection || f.code === fySelection
    );
    if (matched?.id) {
      params.fiscal_year_id = matched.id;
    } else {
      params.fy_code = fySelection;
    }
  }
  return params;
}

export function buildStatementQueryParams({
  fromDate = "",
  toDate = "",
  fySelection = "",
  availableFys = [],
  transactionType = "",
  includeReversed = false,
} = {}) {
  const params = {
    transaction_type: transactionType || undefined,
    include_reversed: includeReversed ? true : undefined,
  };
  if (fromDate) params.from_date = fromDate;
  if (toDate) params.to_date = toDate;
  if (!fromDate && !toDate && fySelection && fySelection !== "CUSTOM") {
    const matched = availableFys.find(
      (f) => f.id === fySelection || f.code === fySelection
    );
    if (matched?.id) {
      params.fiscal_year_id = matched.id;
    } else {
      params.fy_code = fySelection;
    }
  }
  return params;
}
