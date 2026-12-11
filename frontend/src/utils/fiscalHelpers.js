export function getFiscalStatusBadge(status) {
  const key = String(status || "").toUpperCase();
  if (key === "ACTIVE" || key === "OPEN") return "badge-success";
  if (key === "UPCOMING") return "badge-info";
  if (key === "CLOSED") return "badge-neutral";
  return "badge-neutral";
}

export function getDefaultIndianFiscalYearStart(referenceDate = new Date()) {
  const yr = referenceDate.getFullYear();
  const month = referenceDate.getMonth() + 1;
  return month >= 4 ? yr : yr - 1;
}

export function buildIndianFiscalYearPreset(startYear) {
  const y = Number(startYear);
  if (!Number.isInteger(y) || y < 2000 || y > 2100) {
    return null;
  }
  const shortNext = String(y + 1).slice(-2);
  return {
    indian_start_year: y,
    start_date: `${y}-04-01`,
    end_date: `${y + 1}-03-31`,
    code: `FY${y}-${shortNext}`,
    name: `FY ${y}-${shortNext}`,
  };
}

export function validateFiscalYearForm(form) {
  if (form.mode === "indian") {
    const sy = Number(form.indian_start_year);
    if (!Number.isInteger(sy) || sy < 2000 || sy > 2100) {
      return "Enter a valid financial start year between 2000 and 2100.";
    }
    return null;
  }
  if (!form.start_date || !form.end_date) {
    return "Start date and end date are required.";
  }
  if (form.end_date <= form.start_date) {
    return "End date must be later than start date.";
  }
  return null;
}

export function formatFiscalAuditAction(action) {
  const map = {
    FISCAL_YEAR_CREATED: "Financial Year Created",
    FISCAL_YEAR_ACTIVATED: "Financial Year Activated",
    ACCOUNTING_PERIODS_GENERATED: "Monthly Periods Generated",
    ACCOUNTING_PERIOD_CLOSED: "Accounting Period Closed",
    ACCOUNTING_PERIOD_REOPENED: "Accounting Period Reopened",
    FISCAL_YEAR_CLOSED: "Year-End Closing Posted",
  };
  return map[String(action || "").toUpperCase()] || String(action || "");
}
