export const CASH_DENOMINATIONS = [
  { key: "500", label: "₹500 Notes", value: 500 },
  { key: "200", label: "₹200 Notes", value: 200 },
  { key: "100", label: "₹100 Notes", value: 100 },
  { key: "50", label: "₹50 Notes", value: 50 },
  { key: "20", label: "₹20 Notes", value: 20 },
  { key: "10", label: "₹10 Notes", value: 10 },
  { key: "5", label: "₹5 Coins", value: 5 },
  { key: "2", label: "₹2 Coins", value: 2 },
  { key: "1", label: "₹1 Coins", value: 1 },
];

export function computeDenominationTotal(breakdown = {}) {
  let total = 0;
  for (const d of CASH_DENOMINATIONS) {
    const qty = Number(breakdown?.[d.key] || 0);
    if (Number.isFinite(qty) && qty > 0) {
      total += Math.floor(qty) * d.value;
    }
  }
  return Number(total.toFixed(2));
}

export function getReconBadgeClass(status) {
  switch (String(status || "").toUpperCase()) {
    case "MATCHED":
    case "CONFIRMED":
    case "CLOSED":
    case "POSTED":
      return "badge-success";
    case "PARTIAL":
    case "PENDING_VERIFICATION":
    case "PENDING_SETTLEMENT":
    case "REOPENED":
      return "badge-warn";
    case "UNMATCHED":
      return "badge-danger";
    default:
      return "badge-neutral";
  }
}

export function maskAccountDisplay(raw) {
  const cleaned = String(raw || "").replace(/\s+/g, "").trim();
  if (!cleaned) return "—";
  if (cleaned.length <= 4) return `XXXX${cleaned}`;
  return `${"X".repeat(cleaned.length - 4)}${cleaned.slice(-4)}`;
}
