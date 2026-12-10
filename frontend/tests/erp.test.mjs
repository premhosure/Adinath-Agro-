import assert from "node:assert/strict";
import test from "node:test";
import {
  computeExpensePreview,
  computeInvoicePreview,
  computeSalesReturnPreview,
  determineSupplyType,
} from "../src/utils/billingCalc.js";
import {
  amountToIndianWords,
  formatCurrency,
  formatPrice,
  formatQuantity,
} from "../src/utils/formatters.js";
import { buildVisiblePages } from "../src/utils/pagination.js";
import {
  CASH_DENOMINATIONS,
  computeDenominationTotal,
  getReconBadgeClass,
  maskAccountDisplay,
} from "../src/utils/cashBankHelpers.js";
import {
  buildLedgerOverviewQueryParams,
  buildStatementQueryParams,
  formatSignedBalance,
  getAgeingBadgeClass,
} from "../src/utils/ledgerHelpers.js";

test("formatCurrency, formatPrice, and formatQuantity format INR values safely", () => {
  assert.equal(formatPrice(1234.5), "1,234.50");
  assert.equal(formatPrice(null), "0.00");
  assert.equal(formatQuantity(10.5), "10.5");
  assert.equal(formatQuantity(200), "200");
  assert.match(formatCurrency(55000), /55,000\.00/);
});

test("buildVisiblePages computes sliding 5-page windows across bounds", () => {
  assert.deepEqual(buildVisiblePages(1, 1), [1]);
  assert.deepEqual(buildVisiblePages(1, 3), [1, 2, 3]);
  assert.deepEqual(buildVisiblePages(1, 10), [1, 2, 3, 4, 5]);
  assert.deepEqual(buildVisiblePages(5, 10), [3, 4, 5, 6, 7]);
  assert.deepEqual(buildVisiblePages(10, 10), [6, 7, 8, 9, 10]);
});

test("amountToIndianWords formats Rupees and Paise using Indian numbering system", () => {
  assert.equal(amountToIndianWords(1610), "Rupees One Thousand Six Hundred Ten Only.");
  assert.equal(
    amountToIndianWords(125430.5),
    "Rupees One Lakh Twenty Five Thousand Four Hundred Thirty and Fifty Paise Only."
  );
  assert.equal(amountToIndianWords(0), "Rupees Zero Only.");
});

test("determineSupplyType and computeInvoicePreview compute GST, discounts, and round-off", () => {
  assert.equal(determineSupplyType("29", "29", ""), "INTRA_STATE");
  assert.equal(determineSupplyType("29", "27", ""), "INTER_STATE");

  const intra = computeInvoicePreview({
    items: [
      {
        quantity: 2,
        unit_price: 500,
        discount_amount: 100,
        gst_rate: 18,
        is_tax_inclusive: false,
      },
    ],
    invoiceDiscountAmount: 0,
    supplyType: "INTRA_STATE",
    applyRoundOff: true,
  });
  // (2*500 - 100) = 900 taxable; 9% CGST = 81, 9% SGST = 81; total = 1062
  assert.equal(intra.subtotalTaxable, 900);
  assert.equal(intra.itemDiscountTotal, 100);
  assert.equal(intra.cgstTotal, 81);
  assert.equal(intra.sgstTotal, 81);
  assert.equal(intra.igstTotal, 0);
  assert.equal(intra.grandTotal, 1062);

  const inter = computeInvoicePreview({
    items: [
      {
        quantity: 1,
        unit_price: 1180,
        discount_amount: 0,
        gst_rate: 18,
        is_tax_inclusive: true,
      },
    ],
    invoiceDiscountAmount: 0,
    supplyType: "INTER_STATE",
    applyRoundOff: false,
  });
  assert.equal(inter.subtotalTaxable, 1000);
  assert.equal(inter.igstTotal, 180);
  assert.equal(inter.grandTotal, 1180);
});

test("computeSalesReturnPreview and computeExpensePreview compute tax, discounts, and ITC split", () => {
  const retPrev = computeSalesReturnPreview([
    {
      invoiced_base_qty: 100,
      uom_factor: 50,
      return_qty: 1,
      discount_amount: 50,
      invoice_discount_allocated: 50,
      taxable_amount: 900,
      cgst_amount: 81,
      sgst_amount: 81,
      igst_amount: 0,
    },
  ]);
  assert.equal(retPrev.subtotalTaxable, 450);
  assert.equal(retPrev.discountReversedTotal, 50);
  assert.equal(retPrev.cgstTotal, 40.5);
  assert.equal(retPrev.sgstTotal, 40.5);
  assert.equal(retPrev.grandTotal, 531);

  const expPrev = computeExpensePreview({
    supplyType: "INTRA_STATE",
    headerIsItcEligible: false,
    items: [
      {
        quantity: 2,
        unit_price: 500,
        discount_type: "PERCENT",
        discount_value: 10,
        gst_rate: 18,
        is_itc_eligible: true,
      },
      {
        quantity: 1,
        unit_price: 200,
        discount_type: "FIXED",
        discount_value: 20,
        gst_rate: 5,
        is_itc_eligible: false,
      },
    ],
  });
  // Line 1: 1000 - 10% = 900 taxable, 162 GST (ITC) -> 1062
  // Line 2: 200 - 20 = 180 taxable, 9 GST (non-ITC) -> 189
  assert.equal(expPrev.taxableAmount, 1080);
  assert.equal(expPrev.discountTotal, 120);
  assert.equal(expPrev.itcEligibleGst, 162);
  assert.equal(expPrev.nonItcGst, 9);
  assert.equal(expPrev.totalAmount, 1251);
});

test("ledgerHelpers format signed DR/CR balances, ageing badges, and FY/date query params", () => {
  assert.match(formatSignedBalance(1900, "DR"), /1,900\.00 DR$/);
  assert.match(formatSignedBalance(3976, "CR"), /3,976\.00 CR$/);
  assert.match(formatSignedBalance(0, "NIL"), /0\.00$/);

  assert.equal(getAgeingBadgeClass("CURRENT"), "badge-info");
  assert.equal(getAgeingBadgeClass("DAYS_1_30"), "badge-warn");
  assert.equal(getAgeingBadgeClass("DAYS_90_PLUS"), "badge-danger");

  const fys = [{ id: "fy-uuid-1", code: "2026-27", label: "FY 2026-27" }];
  assert.deepEqual(
    buildLedgerOverviewQueryParams({ fySelection: "fy-uuid-1", availableFys: fys, balanceFilter: "overdue" }),
    {
      search: undefined,
      category: undefined,
      status_filter: "all",
      balance_filter: "overdue",
      sort_by: "net_balance",
      sort_dir: "desc",
      fiscal_year_id: "fy-uuid-1",
    }
  );
  assert.deepEqual(
    buildStatementQueryParams({ fromDate: "2026-05-01", toDate: "2026-05-31", includeReversed: true }),
    {
      transaction_type: undefined,
      include_reversed: true,
      from_date: "2026-05-01",
      to_date: "2026-05-31",
    }
  );
});

test("cashBankHelpers compute denominations, badges, and masked account numbers", () => {
  assert.equal(CASH_DENOMINATIONS.length, 9);
  assert.equal(
    computeDenominationTotal({ 500: 3, 200: 2, 50: 1, 10: 4, 5: 2 }),
    2000
  );
  assert.equal(computeDenominationTotal({ 500: -2, 100: 1.9 }), 100);

  assert.equal(getReconBadgeClass("MATCHED"), "badge-success");
  assert.equal(getReconBadgeClass("PARTIAL"), "badge-warn");
  assert.equal(getReconBadgeClass("PENDING_VERIFICATION"), "badge-warn");
  assert.equal(getReconBadgeClass("UNMATCHED"), "badge-danger");
  assert.equal(getReconBadgeClass("IGNORED"), "badge-neutral");

  assert.equal(maskAccountDisplay("123456789012"), "XXXXXXXX9012");
  assert.equal(maskAccountDisplay("1234"), "XXXX1234");
  assert.equal(maskAccountDisplay(""), "—");
});
