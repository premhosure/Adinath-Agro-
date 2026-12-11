export const WIZARD_STEPS = [
  "Details & Tracking",
  "Units & Conversions",
  "Pricing & GST",
  "Opening Stock",
  "Review & Confirm",
];

export function buildInitialWizard(categories = []) {
  return {
    sku: "",
    name: "",
    description: "",
    category_id: categories?.[0]?.id || "",
    barcode: "",
    item_type: "goods",
    hsn_sac_code: "",
    track_batch: false,
    track_expiry: false,
    near_expiry_alert_days: "30",
    base_uom: "bag",
    purchase_uom: "",
    purchase_uom_factor: "",
    default_purchase_uom: "",
    sales_uom: "",
    sales_uom_factor: "",
    default_sales_uom: "",
    default_purchase_price: "0.00",
    default_sale_price: "0.00",
    mrp: "",
    gst_rate: "5.00",
    cess_rate: "0.00",
    is_tax_inclusive: false,
    min_stock_level: "0",
    max_stock_level: "",
    reorder_qty: "0",
    include_opening_stock: false,
    opening_quantity: "",
    opening_effective_date: new Date().toISOString().slice(0, 10),
    opening_unit_cost: "",
    opening_reference: "",
    opening_batch_number: "",
    opening_expiry_date: "",
    is_active: true,
  };
}

export function validateWizardStep(stepIndex, form) {
  const fieldErrors = {};

  if (stepIndex === 0) {
    if (!String(form.sku || "").trim()) {
      fieldErrors.sku = "SKU is required.";
    } else if (String(form.sku).trim().length > 64) {
      fieldErrors.sku = "SKU cannot exceed 64 characters.";
    }
    if (!String(form.name || "").trim()) {
      fieldErrors.name = "Product name is required.";
    }
    if (form.item_type === "service" && (form.track_batch || form.track_expiry)) {
      fieldErrors.track_batch = "Service items do not use batch or expiry tracking.";
    } else if (form.track_expiry && !form.track_batch) {
      fieldErrors.track_expiry = "Enable batch tracking when expiry tracking is enabled.";
    }
    const firstErr = Object.values(fieldErrors)[0] || "";
    return { error: firstErr, fieldErrors };
  }

  if (stepIndex === 1) {
    const baseUom = String(form.base_uom || "").trim();
    if (!baseUom) {
      fieldErrors.base_uom = "Base inventory unit is required.";
    }
    const baseLower = baseUom.toLowerCase();

    const pUom = String(form.purchase_uom || "").trim();
    const pFactor = String(form.purchase_uom_factor ?? "").trim();
    if (pUom) {
      if (pUom.toLowerCase() === baseLower) {
        if (pFactor && Number(pFactor) !== 1) {
          fieldErrors.purchase_uom_factor = "Purchase factor must be 1 when purchase unit matches base unit.";
        }
      } else if (!pFactor || !Number.isFinite(Number(pFactor)) || Number(pFactor) <= 0) {
        fieldErrors.purchase_uom_factor = "Enter a positive conversion factor (> 0) for the purchase unit.";
      }
    } else if (pFactor) {
      fieldErrors.purchase_uom = "Enter a purchase unit name matching this conversion factor.";
    }

    const sUom = String(form.sales_uom || "").trim();
    const sFactor = String(form.sales_uom_factor ?? "").trim();
    if (sUom) {
      if (sUom.toLowerCase() === baseLower) {
        if (sFactor && Number(sFactor) !== 1) {
          fieldErrors.sales_uom_factor = "Sales factor must be 1 when sales unit matches base unit.";
        }
      } else if (!sFactor || !Number.isFinite(Number(sFactor)) || Number(sFactor) <= 0) {
        fieldErrors.sales_uom_factor = "Enter a positive conversion factor (> 0) for the sales unit.";
      }
    } else if (sFactor) {
      fieldErrors.sales_uom = "Enter a sales unit name matching this conversion factor.";
    }

    if (form.track_expiry) {
      const alertDays = Number(form.near_expiry_alert_days);
      if (!Number.isInteger(alertDays) || alertDays < 1 || alertDays > 365) {
        fieldErrors.near_expiry_alert_days = "Near-expiry alert window must be a whole number from 1 to 365 days.";
      }
    }

    const firstErr = Object.values(fieldErrors)[0] || "";
    return { error: firstErr, fieldErrors };
  }

  if (stepIndex === 2) {
    const ppRaw = String(form.default_purchase_price ?? "").trim();
    const spRaw = String(form.default_sale_price ?? "").trim();
    const gstRaw = String(form.gst_rate ?? "").trim();
    const pp = ppRaw === "" ? NaN : Number(ppRaw);
    const sp = spRaw === "" ? NaN : Number(spRaw);
    const gst = gstRaw === "" ? NaN : Number(gstRaw);
    const cess = Number(form.cess_rate || 0);
    const minS = Number(form.min_stock_level || 0);
    const maxRaw = String(form.max_stock_level ?? "").trim();
    const maxS = maxRaw ? Number(maxRaw) : null;

    if (!Number.isFinite(pp) || pp < 0) fieldErrors.default_purchase_price = "Purchase price must be 0 or greater.";
    if (!Number.isFinite(sp) || sp < 0) fieldErrors.default_sale_price = "Selling price must be 0 or greater.";
    if (String(form.mrp ?? "").trim() && (!Number.isFinite(Number(form.mrp)) || Number(form.mrp) < 0)) {
      fieldErrors.mrp = "MRP must be 0 or greater.";
    }
    if (!Number.isFinite(gst) || gst < 0 || gst > 100) {
      fieldErrors.gst_rate = "GST rate must be between 0 and 100.";
    }
    if (!Number.isFinite(cess) || cess < 0 || cess > 100) {
      fieldErrors.cess_rate = "Cess rate must be between 0 and 100.";
    }
    if (!Number.isFinite(minS) || minS < 0) {
      fieldErrors.min_stock_level = "Minimum stock level must be 0 or greater.";
    }
    if (maxS !== null && (!Number.isFinite(maxS) || maxS < minS)) {
      fieldErrors.max_stock_level = "Maximum stock cannot be less than minimum stock.";
    }
    if (String(form.reorder_qty ?? "").trim() && (!Number.isFinite(Number(form.reorder_qty)) || Number(form.reorder_qty) < 0)) {
      fieldErrors.reorder_qty = "Suggested reorder quantity must be 0 or greater.";
    }

    const firstErr = Object.values(fieldErrors)[0] || "";
    return { error: firstErr, fieldErrors };
  }

  if (stepIndex === 3 && form.include_opening_stock && form.item_type === "goods") {
    const qtyRaw = String(form.opening_quantity ?? "").trim();
    const qty = qtyRaw === "" ? NaN : Number(qtyRaw);
    const costRaw = String(form.opening_unit_cost ?? "").trim();
    const cost = costRaw !== "" ? Number(costRaw) : Number(form.default_purchase_price || 0);
    if (!Number.isFinite(qty) || qty <= 0) {
      fieldErrors.opening_quantity = "Opening stock quantity must be greater than 0.";
    }
    if (!Number.isFinite(cost) || cost < 0) {
      fieldErrors.opening_unit_cost = "Opening stock unit cost must be 0 or greater.";
    }
    if (!form.opening_effective_date) {
      fieldErrors.opening_effective_date = "Effective date is required for opening stock.";
    }
    if (form.track_batch && !String(form.opening_batch_number || "").trim()) {
      fieldErrors.opening_batch_number = "Batch number is required for opening stock of a batch-tracked product.";
    }
    if (form.track_expiry) {
      if (!form.opening_expiry_date) {
        fieldErrors.opening_expiry_date = "Expiry date is required for expiry-tracked opening stock.";
      } else if (form.opening_effective_date && form.opening_expiry_date <= form.opening_effective_date) {
        fieldErrors.opening_expiry_date = "Expiry date must be later than the opening stock effective date.";
      }
    }
  }

  const firstErr = Object.values(fieldErrors)[0] || "";
  return { error: firstErr, fieldErrors };
}

export function resolveWizardStepTransition(currentStep, targetStep, form) {
  if (targetStep < 0 || targetStep >= WIZARD_STEPS.length) {
    return { allowed: false, nextStep: currentStep, error: "Invalid wizard step.", fieldErrors: {} };
  }
  if (targetStep <= currentStep) {
    return { allowed: true, nextStep: targetStep, error: "", fieldErrors: {} };
  }
  for (let i = currentStep; i < targetStep; i += 1) {
    const check = validateWizardStep(i, form);
    if (check.error) {
      return {
        allowed: false,
        nextStep: i,
        error: check.error,
        fieldErrors: check.fieldErrors,
      };
    }
  }
  return { allowed: true, nextStep: targetStep, error: "", fieldErrors: {} };
}

export function computeCatalogImportEligibility(preview, includeReviewRows = true) {
  const rows = preview?.rows || [];
  const summary = preview?.summary || null;

  const newCleanCount = rows.filter((r) => r.action === "CREATE" && !r.review_required).length;
  const newReviewCount = rows.filter((r) => r.action === "CREATE" && r.review_required).length;
  const eligibleCount = rows.filter(
    (r) => r.action === "CREATE" && (includeReviewRows || !r.review_required)
  ).length;
  const skippedReviewNewCount = includeReviewRows ? 0 : newReviewCount;

  const existingCount = rows.filter((r) => r.action === "SKIP_EXISTING").length;
  const duplicateCount = rows.filter((r) => r.action === "DUPLICATE").length;
  const invalidCount = rows.filter((r) => r.action === "INVALID").length;
  const reviewNotesCount = rows.filter((r) => r.review_required).length;
  const dupDetails =
    summary?.duplicate_details && summary.duplicate_details.length > 0
      ? summary.duplicate_details
      : rows
          .filter((r) => r.action === "DUPLICATE")
          .map(
            (r) =>
              `Sl. #${r.source_serial_no} ${r.original_description} -> duplicate of Sl. #${r.duplicate_of_serial_no} (${r.duplicate_of_sku || "canonical"})`
          );

  let zeroEligibleReason = "";
  if (preview && eligibleCount === 0) {
    if (newReviewCount > 0 && !includeReviewRows) {
      zeroEligibleReason = `${newReviewCount} new product(s) require review and are currently excluded. Enable "Include review-flagged rows" above to import them with zero opening stock.`;
    } else if (invalidCount > 0 && newCleanCount === 0 && newReviewCount === 0) {
      zeroEligibleReason = `0 eligible products to import (${invalidCount} invalid row(s), ${existingCount} already in catalog, ${duplicateCount} duplicate(s)). Correct the invalid row validation errors before importing.`;
    } else {
      const dupMsg =
        duplicateCount > 0
          ? ` and ${duplicateCount} source duplicate(s) consolidated without duplicating masters (${dupDetails.join("; ")})`
          : "";
      zeroEligibleReason = `All ${existingCount} unique product(s) already match existing masters in your catalog${dupMsg}. Existing product details, prices, and stock are preserved.`;
    }
  }

  return {
    totalRows: rows.length,
    newCleanCount,
    newReviewCount,
    eligibleCount,
    skippedReviewNewCount,
    existingCount,
    duplicateCount,
    invalidCount,
    reviewNotesCount,
    dupDetails,
    zeroEligibleReason,
  };
}
