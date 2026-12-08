import { amountToIndianWords } from "./formatters.js";

function r2(n) {
  return Math.round((Number(n || 0) + Number.EPSILON) * 100) / 100;
}

export function determineSupplyType(storeStateCode, customerStateCode, placeOfSupplyStateCode) {
  const store = (storeStateCode || "").trim();
  const pos = (placeOfSupplyStateCode || customerStateCode || store).trim();
  if (store && pos && store !== pos) {
    return "INTER_STATE";
  }
  return "INTRA_STATE";
}

/**
 * Compute live invoice preview matching the backend billing rounding & GST breakup logic.
 */
export function computeInvoicePreview({
  items = [],
  invoiceDiscountAmount = 0,
  supplyType = "INTRA_STATE",
  applyRoundOff = true,
}) {
  const staged = items.map((item) => {
    const qty = Number(item.quantity || 0);
    const price = Number(item.unit_price || 0);
    const itemDisc = Math.min(r2(item.discount_amount || 0), r2(qty * price));
    const netLine = r2(r2(qty * price) - itemDisc);
    const gstRate = Number(item.gst_rate || 0);
    const isInc = Boolean(item.is_tax_inclusive);
    const baseBeforeInvDisc =
      isInc && gstRate > 0 ? r2(netLine / (1 + gstRate / 100)) : netLine;
    return {
      ...item,
      item_discount: itemDisc,
      gst_rate: gstRate,
      base_before_inv_disc: baseBeforeInvDisc,
    };
  });

  const subtotalTaxable = r2(
    staged.reduce((acc, s) => acc + s.base_before_inv_disc, 0)
  );
  const invDiscReq = Math.min(r2(invoiceDiscountAmount || 0), subtotalTaxable);

  let allocatedSoFar = 0;
  const posIndices = staged
    .map((s, i) => (s.base_before_inv_disc > 0 ? i : -1))
    .filter((i) => i >= 0);
  const lastPosIdx = posIndices.length ? posIndices[posIndices.length - 1] : -1;

  const computedLines = staged.map((row, idx) => {
    let alloc = 0;
    if (invDiscReq > 0 && row.base_before_inv_disc > 0 && subtotalTaxable > 0) {
      if (idx === lastPosIdx) {
        alloc = r2(invDiscReq - allocatedSoFar);
      } else {
        alloc = Math.min(
          r2((row.base_before_inv_disc / subtotalTaxable) * invDiscReq),
          r2(invDiscReq - allocatedSoFar)
        );
      }
    }
    allocatedSoFar = r2(allocatedSoFar + alloc);

    const taxable = r2(row.base_before_inv_disc - alloc);
    let cgst = 0;
    let sgst = 0;
    let igst = 0;
    if (supplyType === "INTRA_STATE") {
      const halfRate = r2(row.gst_rate / 2);
      const otherRate = r2(row.gst_rate - halfRate);
      cgst = r2((taxable * halfRate) / 100);
      sgst = r2((taxable * otherRate) / 100);
    } else {
      igst = r2((taxable * row.gst_rate) / 100);
    }
    const tax = r2(cgst + sgst + igst);
    return {
      ...row,
      invoice_discount_allocated: alloc,
      taxable_amount: taxable,
      cgst_amount: cgst,
      sgst_amount: sgst,
      igst_amount: igst,
      tax_amount: tax,
      line_total: r2(taxable + tax),
    };
  });

  const itemDiscountTotal = r2(
    computedLines.reduce((acc, l) => acc + l.item_discount, 0)
  );
  const taxableAfterDiscount = r2(
    computedLines.reduce((acc, l) => acc + l.taxable_amount, 0)
  );
  const cgstTotal = r2(computedLines.reduce((acc, l) => acc + l.cgst_amount, 0));
  const sgstTotal = r2(computedLines.reduce((acc, l) => acc + l.sgst_amount, 0));
  const igstTotal = r2(computedLines.reduce((acc, l) => acc + l.igst_amount, 0));
  const taxTotal = r2(cgstTotal + sgstTotal + igstTotal);
  const preRoundTotal = r2(taxableAfterDiscount + taxTotal);
  const grandTotal = applyRoundOff ? Math.round(preRoundTotal) : preRoundTotal;
  const roundOffAmount = r2(grandTotal - preRoundTotal);

  return {
    lines: computedLines,
    totalQuantity: computedLines.reduce((acc, l) => acc + Number(l.quantity || 0), 0),
    subtotalTaxable,
    itemDiscountTotal,
    invoiceDiscountAmount: invDiscReq,
    taxableAfterDiscount,
    cgstTotal,
    sgstTotal,
    igstTotal,
    taxTotal,
    roundOffAmount,
    grandTotal,
    amountInWords: amountToIndianWords(grandTotal),
  };
}

/**
 * Compute live sales return preview matching backend proportional snapshot logic.
 */
export function computeSalesReturnPreview(lines = []) {
  let subtotalTaxable = 0;
  let discountReversedTotal = 0;
  let cgstTotal = 0;
  let sgstTotal = 0;
  let igstTotal = 0;
  let totalReturnQty = 0;

  const computed = lines.map((line) => {
    const qty = Number(line.return_qty || 0);
    const factor = Number(line.uom_factor || 1);
    const baseQty = qty * factor;
    const origBase = Number(line.invoiced_base_qty || 1);
    const ratio = origBase > 0 ? Math.min(1, baseQty / origBase) : 0;

    const discRev = r2(
      (Number(line.discount_amount || 0) + Number(line.invoice_discount_allocated || 0)) * ratio
    );
    const taxable = r2(Number(line.taxable_amount || 0) * ratio);
    const cgst = r2(Number(line.cgst_amount || 0) * ratio);
    const sgst = r2(Number(line.sgst_amount || 0) * ratio);
    const igst = r2(Number(line.igst_amount || 0) * ratio);
    const tax = r2(cgst + sgst + igst);
    const lineTotal = r2(taxable + tax);

    totalReturnQty += qty;
    subtotalTaxable = r2(subtotalTaxable + taxable);
    discountReversedTotal = r2(discountReversedTotal + discRev);
    cgstTotal = r2(cgstTotal + cgst);
    sgstTotal = r2(sgstTotal + sgst);
    igstTotal = r2(igstTotal + igst);

    return {
      ...line,
      return_base_qty: baseQty,
      discount_reversed_amount: discRev,
      computed_taxable: taxable,
      computed_cgst: cgst,
      computed_sgst: sgst,
      computed_igst: igst,
      computed_tax: tax,
      computed_total: lineTotal,
    };
  });

  const taxTotal = r2(cgstTotal + sgstTotal + igstTotal);
  const grandTotal = r2(subtotalTaxable + taxTotal);

  return {
    lines: computed,
    totalReturnQty,
    subtotalTaxable,
    discountReversedTotal,
    cgstTotal,
    sgstTotal,
    igstTotal,
    taxTotal,
    grandTotal,
    amountInWords: amountToIndianWords(grandTotal),
  };
}

/**
 * Compute live operating expense preview with fixed/percent discounts and explicit GST ITC tracking.
 */
export function computeExpensePreview({
  items = [],
  supplyType = "INTRA_STATE",
  headerIsItcEligible = false,
}) {
  let subtotalAmount = 0;
  let discountTotal = 0;
  let taxableAmount = 0;
  let cgstAmount = 0;
  let sgstAmount = 0;
  let igstAmount = 0;
  let itcEligibleGst = 0;
  let nonItcGst = 0;

  const computed = items.map((item) => {
    const qty = Number(item.quantity || 0);
    const price = Number(item.unit_price || 0);
    const gross = r2(qty * price);
    const discType = item.discount_type === "PERCENT" ? "PERCENT" : "FIXED";
    const discVal = Number(item.discount_value || 0);
    const discAmt =
      discType === "PERCENT"
        ? r2((gross * Math.min(100, Math.max(0, discVal))) / 100)
        : Math.min(gross, r2(Math.max(0, discVal)));
    const taxable = r2(gross - discAmt);
    const gstRate = Number(item.gst_rate || 0);
    const gst = r2((taxable * gstRate) / 100);
    const cgst = supplyType === "INTRA_STATE" ? r2(gst / 2) : 0;
    const sgst = supplyType === "INTRA_STATE" ? r2(gst - cgst) : 0;
    const igst = supplyType === "INTER_STATE" ? gst : 0;
    const itc =
      item.is_itc_eligible !== undefined && item.is_itc_eligible !== null
        ? Boolean(item.is_itc_eligible)
        : Boolean(headerIsItcEligible);
    const lineTotal = r2(taxable + gst);

    subtotalAmount = r2(subtotalAmount + gross);
    discountTotal = r2(discountTotal + discAmt);
    taxableAmount = r2(taxableAmount + taxable);
    cgstAmount = r2(cgstAmount + cgst);
    sgstAmount = r2(sgstAmount + sgst);
    igstAmount = r2(igstAmount + igst);
    if (itc) itcEligibleGst = r2(itcEligibleGst + gst);
    else nonItcGst = r2(nonItcGst + gst);

    return {
      ...item,
      gross_amount: gross,
      discount_amount: discAmt,
      taxable_amount: taxable,
      cgst_amount: cgst,
      sgst_amount: sgst,
      igst_amount: igst,
      gst_amount: gst,
      is_itc_eligible: itc,
      total_amount: lineTotal,
    };
  });

  const gstAmount = r2(cgstAmount + sgstAmount + igstAmount);
  const totalAmount = r2(taxableAmount + gstAmount);

  return {
    lines: computed,
    subtotalAmount,
    discountTotal,
    taxableAmount,
    cgstAmount,
    sgstAmount,
    igstAmount,
    gstAmount,
    itcEligibleGst,
    nonItcGst,
    totalAmount,
    amountInWords: amountToIndianWords(totalAmount),
  };
}
