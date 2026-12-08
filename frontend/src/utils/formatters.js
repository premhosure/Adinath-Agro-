const inrFormatter = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const inrWholeFormatter = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  minimumFractionDigits: 0,
  maximumFractionDigits: 2,
});

const decimalFormatter = new Intl.NumberFormat("en-IN", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const qtyFormatter = new Intl.NumberFormat("en-IN", {
  minimumFractionDigits: 0,
  maximumFractionDigits: 3,
});

export function formatCurrency(value) {
  const num = Number(value ?? 0);
  return Number.isFinite(num) ? inrFormatter.format(num) : "₹0.00";
}

export function formatKpiCurrency(value) {
  const num = Number(value ?? 0);
  return Number.isFinite(num) ? inrWholeFormatter.format(num) : "₹0";
}

export function formatPrice(value) {
  const num = Number(value ?? 0);
  return Number.isFinite(num) ? decimalFormatter.format(num) : "0.00";
}

export function formatQuantity(value) {
  const num = Number(value ?? 0);
  return Number.isFinite(num) ? qtyFormatter.format(num) : "0";
}

export function formatTodayLabel() {
  return new Date().toLocaleDateString("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
  });
}

const ONES = [
  "",
  "One",
  "Two",
  "Three",
  "Four",
  "Five",
  "Six",
  "Seven",
  "Eight",
  "Nine",
  "Ten",
  "Eleven",
  "Twelve",
  "Thirteen",
  "Fourteen",
  "Fifteen",
  "Sixteen",
  "Seventeen",
  "Eighteen",
  "Nineteen",
];
const TENS = [
  "",
  "",
  "Twenty",
  "Thirty",
  "Forty",
  "Fifty",
  "Sixty",
  "Seventy",
  "Eighty",
  "Ninety",
];

function twoDigitWords(n) {
  if (n < 20) return ONES[n];
  return `${TENS[Math.floor(n / 10)]} ${ONES[n % 10]}`.trim();
}

function intToIndianWords(n) {
  if (n === 0) return "Zero";
  const parts = [];
  const crores = Math.floor(n / 10_000_000);
  let rem = n % 10_000_000;
  const lakhs = Math.floor(rem / 100_000);
  rem %= 100_000;
  const thousands = Math.floor(rem / 1000);
  rem %= 1000;
  const hundreds = Math.floor(rem / 100);
  rem %= 100;

  if (crores > 0) parts.push(`${intToIndianWords(crores)} Crore`);
  if (lakhs > 0) parts.push(`${twoDigitWords(lakhs)} Lakh`);
  if (thousands > 0) parts.push(`${twoDigitWords(thousands)} Thousand`);
  if (hundreds > 0) parts.push(`${ONES[hundreds]} Hundred`);
  if (rem > 0) parts.push(twoDigitWords(rem));
  return parts.filter(Boolean).join(" ").trim();
}

export function amountToIndianWords(amount) {
  const num = Math.abs(Number(amount ?? 0));
  if (!Number.isFinite(num)) return "Rupees Zero Only.";
  const rounded = Math.round(num * 100) / 100;
  const rupees = Math.floor(rounded);
  const paise = Math.round((rounded - rupees) * 100);
  const rWords = intToIndianWords(rupees);
  if (paise > 0) {
    return `Rupees ${rWords} and ${twoDigitWords(paise)} Paise Only.`;
  }
  return `Rupees ${rWords} Only.`;
}
