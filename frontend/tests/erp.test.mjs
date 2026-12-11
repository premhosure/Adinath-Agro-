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
  canAccessSystemHealth,
  describeUserAgent,
  formatRoleLabel,
  getSettingsValidationBadge,
  getSystemHealthStatusBadge,
  hasAuthPermission,
  normalizeIndianPhoneInput,
  validatePasswordStrength,
} from "../src/utils/authHelpers.js";
import {
  buildInitialWizard,
  computeCatalogImportEligibility,
  resolveWizardStepTransition,
  validateWizardStep,
} from "../src/utils/inventoryHelpers.js";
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
import {
  buildIndianFiscalYearPreset,
  formatFiscalAuditAction,
  getDefaultIndianFiscalYearStart,
  getFiscalStatusBadge,
  validateFiscalYearForm,
} from "../src/utils/fiscalHelpers.js";
import {
  buildAuditQueryParams,
  canAccessAuditLogs,
  formatAuditSnapshot,
  getAuditStatusBadge,
} from "../src/utils/auditHelpers.js";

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

test("authHelpers validate passwords, normalize Indian mobile numbers, check RBAC, and parse user agents", () => {
  assert.match(validatePasswordStrength("short", "short"), /at least 8 characters/);
  assert.match(validatePasswordStrength("lowercase123", "lowercase123"), /uppercase letter/);
  assert.match(validatePasswordStrength("PasswordOnly", "PasswordOnly"), /digit/);
  assert.match(validatePasswordStrength("StrongPass1", "Mismatch2"), /do not match/);
  assert.equal(validatePasswordStrength("StrongPass1", "StrongPass1"), null);

  assert.deepEqual(normalizeIndianPhoneInput("9876543210"), { normalized: "+919876543210", error: null });
  assert.deepEqual(normalizeIndianPhoneInput("098765-43210"), { normalized: "+919876543210", error: null });
  assert.equal(normalizeIndianPhoneInput("1234567890").normalized, null);

  assert.equal(hasAuthPermission({ roles: ["owner"], permissions: [] }, "users:manage"), true);
  assert.equal(hasAuthPermission({ roles: ["admin"], permissions: ["users:view"] }, "users:manage"), false);
  assert.equal(hasAuthPermission({ roles: ["sales_staff"], permissions: ["billing:create"] }, "billing:create"), true);

  assert.equal(formatRoleLabel("sales_staff"), "Sales Staff");
  assert.equal(describeUserAgent("Mozilla/5.0 (Windows NT 10.0) Chrome/130.0.0.0"), "Google Chrome on Windows");
});

test("inventoryHelpers validate wizard step transitions, conversions, opening stock, and PDF import eligibility", () => {
  const cats = [{ id: "cat-1", name: "Fertilizers" }];
  const form = buildInitialWizard(cats);

  // Blocked moving from step 0 -> step 2 when required SKU/Name missing
  const failStep0 = resolveWizardStepTransition(0, 2, form);
  assert.equal(failStep0.allowed, false);
  assert.equal(failStep0.nextStep, 0);
  assert.match(failStep0.fieldErrors.sku, /SKU is required/);

  // Valid Step 0 & Step 1 (with secondary units optional or valid positive factor)
  const validForm = {
    ...form,
    sku: "WIZ-001",
    name: "Test Agro Fertilizer",
    base_uom: "bag",
    purchase_uom: "Case",
    purchase_uom_factor: "10",
    sales_uom: "",
    sales_uom_factor: "",
  };
  const jumpToPrice = resolveWizardStepTransition(1, 2, validForm);
  assert.equal(jumpToPrice.allowed, true);
  assert.equal(jumpToPrice.nextStep, 2);

  // Direct jump from Units & Conversions (1) -> Opening Stock (3) works when Pricing defaults are valid
  const jumpToOpening = resolveWizardStepTransition(1, 3, validForm);
  assert.equal(jumpToOpening.allowed, true);
  assert.equal(jumpToOpening.nextStep, 3);

  // Invalid factor on Units & Conversions blocks progression with field-level error
  const badFactorForm = { ...validForm, purchase_uom_factor: "0" };
  const failUnits = resolveWizardStepTransition(1, 2, badFactorForm);
  assert.equal(failUnits.allowed, false);
  assert.equal(failUnits.nextStep, 1);
  assert.match(failUnits.fieldErrors.purchase_uom_factor, /positive conversion factor/);

  // Moving backward never loses validation or blocks navigation
  const back = resolveWizardStepTransition(3, 1, badFactorForm);
  assert.equal(back.allowed, true);
  assert.equal(back.nextStep, 1);

  // Zero opening stock does not block Opening Stock -> Review & Confirm (3 -> 4)
  const toReviewNoStock = resolveWizardStepTransition(3, 4, validForm);
  assert.equal(toReviewNoStock.allowed, true);
  assert.equal(toReviewNoStock.nextStep, 4);

  // Batch & expiry opening stock rules enforce batch number and future expiry date
  const batchOpenForm = {
    ...validForm,
    track_batch: true,
    track_expiry: true,
    include_opening_stock: true,
    opening_quantity: "5",
    opening_effective_date: "2026-06-01",
    opening_batch_number: "",
    opening_expiry_date: "2026-05-01",
  };
  const openCheck = validateWizardStep(3, batchOpenForm);
  assert.match(openCheck.fieldErrors.opening_batch_number, /Batch number is required/);
  assert.match(openCheck.fieldErrors.opening_expiry_date, /later than the opening stock effective date/);

  // PDF 109 existing + 1 duplicate yields clear explanation for 0 eligible
  const pdf110Zero = computeCatalogImportEligibility(
    {
      summary: {
        duplicate_details: ["Sl. #7 Strike (IIL) 500 Gm -> duplicate of Sl. #13 (PDF-013)"],
      },
      rows: [
        ...Array.from({ length: 109 }, (_, idx) => ({
          source_serial_no: idx + 1,
          action: "SKIP_EXISTING",
          review_required: idx === 7,
        })),
        {
          source_serial_no: 7,
          original_description: "Strike (IIL) 500 Gm",
          action: "DUPLICATE",
          review_required: true,
          duplicate_of_serial_no: 13,
          duplicate_of_sku: "PDF-013",
        },
      ],
    },
    true
  );
  assert.equal(pdf110Zero.eligibleCount, 0);
  assert.equal(pdf110Zero.existingCount, 109);
  assert.equal(pdf110Zero.duplicateCount, 1);
  assert.match(pdf110Zero.zeroEligibleReason, /109 unique product/);
  assert.match(pdf110Zero.zeroEligibleReason, /Sl\. #7/);

  // Mixed clean, review-flagged, and invalid eligibility counts
  const mixedPreview = {
    summary: {},
    rows: [
      { source_serial_no: 1, action: "CREATE", review_required: false },
      { source_serial_no: 2, action: "CREATE", review_required: true },
      { source_serial_no: 3, action: "INVALID", review_required: false },
    ],
  };
  assert.equal(computeCatalogImportEligibility(mixedPreview, true).eligibleCount, 2);
  assert.equal(computeCatalogImportEligibility(mixedPreview, false).eligibleCount, 1);
  assert.equal(computeCatalogImportEligibility(mixedPreview, true).invalidCount, 1);
});

test("fiscalHelpers compute Indian FY presets, validation, badges, and audit action labels", () => {
  assert.equal(getDefaultIndianFiscalYearStart(new Date(2026, 3, 1)), 2026); // April 1 -> FY 2026-27
  assert.equal(getDefaultIndianFiscalYearStart(new Date(2027, 2, 31)), 2026); // March 31 -> FY 2026-27

  const preset = buildIndianFiscalYearPreset(2026);
  assert.deepEqual(preset, {
    indian_start_year: 2026,
    start_date: "2026-04-01",
    end_date: "2027-03-31",
    code: "FY2026-27",
    name: "FY 2026-27",
  });
  assert.equal(buildIndianFiscalYearPreset(1990), null);

  assert.equal(getFiscalStatusBadge("ACTIVE"), "badge-success");
  assert.equal(getFiscalStatusBadge("OPEN"), "badge-success");
  assert.equal(getFiscalStatusBadge("UPCOMING"), "badge-info");
  assert.equal(getFiscalStatusBadge("CLOSED"), "badge-neutral");

  assert.match(
    validateFiscalYearForm({ mode: "custom", start_date: "2026-04-01", end_date: "2026-03-31" }),
    /later than start date/
  );
  assert.equal(
    validateFiscalYearForm({ mode: "custom", start_date: "2026-04-01", end_date: "2027-03-31" }),
    null
  );
  assert.equal(formatFiscalAuditAction("ACCOUNTING_PERIOD_REOPENED"), "Accounting Period Reopened");
});

test("auditHelpers enforce owner/admin RBAC, status badges, snapshots, and query params", () => {
  assert.equal(canAccessAuditLogs({ roles: ["owner"], permissions: [] }), true);
  assert.equal(canAccessAuditLogs({ roles: ["admin"], permissions: ["audit:view"] }), true);
  assert.equal(canAccessAuditLogs({ roles: ["admin"], permissions: ["users:view"] }), false);
  assert.equal(canAccessAuditLogs({ roles: ["manager"], permissions: ["audit:view"] }), false);
  assert.equal(canAccessAuditLogs(null), false);

  assert.equal(getAuditStatusBadge("SUCCESS"), "badge-success");
  assert.equal(getAuditStatusBadge("WARNING"), "badge-warn");
  assert.equal(getAuditStatusBadge("FAILED"), "badge-danger");

  assert.deepEqual(
    buildAuditQueryParams({
      page: 2,
      pageSize: 50,
      sortBy: "action",
      sortDir: "asc",
      module: "AUTHENTICATION",
      search: "  LOGIN  ",
    }),
    {
      page: 2,
      page_size: 50,
      sort_by: "action",
      sort_dir: "asc",
      module: "AUTHENTICATION",
      search: "LOGIN",
    }
  );
  assert.equal(formatAuditSnapshot(null), "No snapshot recorded");
  assert.match(formatAuditSnapshot({ entry_number: "JE-0001" }), /JE-0001/);
});

test("authHelpers systemHealth RBAC and status badge mapping behave accurately", () => {
  assert.equal(canAccessSystemHealth({ roles: ["owner"], permissions: [] }), true);
  assert.equal(canAccessSystemHealth({ roles: ["admin"], permissions: ["settings:manage"] }), true);
  assert.equal(canAccessSystemHealth({ roles: ["admin"], permissions: ["users:view"] }), false);
  assert.equal(canAccessSystemHealth({ roles: ["manager"], permissions: ["settings:manage"] }), false);
  assert.equal(canAccessSystemHealth(null), false);

  assert.equal(getSystemHealthStatusBadge("Operational"), "badge-success");
  assert.equal(getSystemHealthStatusBadge("Warning"), "badge-warn");
  assert.equal(getSystemHealthStatusBadge("Unavailable"), "badge-danger");
  assert.equal(getSystemHealthStatusBadge("Not Configured"), "badge-neutral");

  assert.equal(getSettingsValidationBadge("Valid"), "badge-success");
  assert.equal(getSettingsValidationBadge("Missing"), "badge-warn");
  assert.equal(getSettingsValidationBadge("Requires verification"), "badge-warn");
  assert.equal(getSettingsValidationBadge("Invalid"), "badge-danger");
});
