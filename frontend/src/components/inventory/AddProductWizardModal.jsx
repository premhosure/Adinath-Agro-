import { useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, ChevronLeft, ChevronRight, Layers, X } from "lucide-react";
import { formatPrice, formatQuantity } from "../../utils/formatters";

const STEPS = [
  "Details & Tracking",
  "Units & Conversions",
  "Pricing & GST",
  "Opening Stock",
  "Review & Confirm",
];

function buildInitialWizard(categories) {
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

function validateStep(stepIndex, form) {
  if (stepIndex === 0) {
    if (!form.sku.trim()) return "SKU is required.";
    if (!form.name.trim()) return "Product name is required.";
    if (form.track_expiry && !form.track_batch) {
      return "Enable batch tracking when expiry tracking is enabled.";
    }
    if (form.item_type === "service" && (form.track_batch || form.track_expiry)) {
      return "Service items do not use batch or expiry tracking.";
    }
    return "";
  }
  if (stepIndex === 1) {
    if (!form.base_uom.trim()) return "Base inventory unit is required.";
    const baseLower = form.base_uom.trim().toLowerCase();
    const pUom = form.purchase_uom.trim();
    const pFactor = form.purchase_uom_factor.trim();
    if (pUom) {
      if (pUom.toLowerCase() === baseLower) {
        if (pFactor && Number(pFactor) !== 1) return "Purchase factor must be 1 when unit matches base unit.";
      } else if (!pFactor || Number(pFactor) <= 0) {
        return "Purchase conversion factor (> 0) is required when purchase unit differs from base unit.";
      }
    } else if (pFactor) {
      return "Enter a purchase unit name for the conversion factor.";
    }
    const sUom = form.sales_uom.trim();
    const sFactor = form.sales_uom_factor.trim();
    if (sUom) {
      if (sUom.toLowerCase() === baseLower) {
        if (sFactor && Number(sFactor) !== 1) return "Sales factor must be 1 when unit matches base unit.";
      } else if (!sFactor || Number(sFactor) <= 0) {
        return "Sales conversion factor (> 0) is required when sales unit differs from base unit.";
      }
    } else if (sFactor) {
      return "Enter a sales unit name for the conversion factor.";
    }
    return "";
  }
  if (stepIndex === 2) {
    const pp = Number(form.default_purchase_price);
    const sp = Number(form.default_sale_price);
    const gst = Number(form.gst_rate);
    const cess = Number(form.cess_rate || 0);
    const minS = Number(form.min_stock_level);
    const maxS = form.max_stock_level.trim() ? Number(form.max_stock_level) : null;
    if (!Number.isFinite(pp) || pp < 0) return "Purchase price must be 0 or greater.";
    if (!Number.isFinite(sp) || sp < 0) return "Selling price must be 0 or greater.";
    if (form.mrp.trim() && (!Number.isFinite(Number(form.mrp)) || Number(form.mrp) < 0)) {
      return "MRP must be 0 or greater.";
    }
    if (!Number.isFinite(gst) || gst < 0 || gst > 100) return "GST rate must be between 0 and 100.";
    if (!Number.isFinite(cess) || cess < 0 || cess > 100) return "Cess rate must be between 0 and 100.";
    if (!Number.isFinite(minS) || minS < 0) return "Minimum stock must be 0 or greater.";
    if (maxS !== null && (!Number.isFinite(maxS) || maxS < minS)) {
      return "Maximum stock cannot be less than minimum stock.";
    }
    return "";
  }
  if (stepIndex === 3 && form.include_opening_stock && form.item_type === "goods") {
    const qty = Number(form.opening_quantity);
    const cost = form.opening_unit_cost.trim() !== "" ? Number(form.opening_unit_cost) : Number(form.default_purchase_price || 0);
    if (!Number.isFinite(qty) || qty <= 0) return "Opening stock quantity must be greater than 0.";
    if (!Number.isFinite(cost) || cost < 0) return "Opening stock unit cost must be 0 or greater.";
    if (!form.opening_effective_date) return "Effective date is required for opening stock.";
    if (form.track_batch && !form.opening_batch_number.trim()) {
      return "Batch number is required for opening stock of a batch-tracked product.";
    }
    if (form.track_expiry) {
      if (!form.opening_expiry_date) return "Expiry date is required for expiry-tracked opening stock.";
      if (form.opening_expiry_date <= form.opening_effective_date) {
        return "Expiry date must be later than the opening stock effective date.";
      }
    }
  }
  return "";
}

export default function AddProductWizardModal({ isOpen, onClose, onSave, categories }) {
  const [step, setStep] = useState(0);
  const [form, setForm] = useState(() => buildInitialWizard(categories));
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!isOpen) return;
    setStep(0);
    setError("");
    setForm(buildInitialWizard(categories));
  }, [isOpen, categories]);

  if (!isOpen) return null;

  const setField = (key, val) => setForm((prev) => ({ ...prev, [key]: val }));

  const effectiveOpenCost =
    form.opening_unit_cost.trim() !== ""
      ? Number(form.opening_unit_cost || 0)
      : Number(form.default_purchase_price || 0);
  const estimatedOpeningValue =
    form.include_opening_stock && form.item_type === "goods"
      ? Number(form.opening_quantity || 0) * effectiveOpenCost
      : 0;

  const selectedCategory = (categories || []).find((c) => c.id === form.category_id);

  function handleNext() {
    const err = validateStep(step, form);
    if (err) {
      setError(err);
      return;
    }
    setError("");
    if (step === 2 && form.opening_unit_cost.trim() === "") {
      setField("opening_unit_cost", String(form.default_purchase_price || "0.00"));
    }
    setStep((s) => Math.min(STEPS.length - 1, s + 1));
  }

  async function handleFinish() {
    for (let i = 0; i <= 3; i += 1) {
      const err = validateStep(i, form);
      if (err) {
        setStep(i);
        setError(err);
        return;
      }
    }
    setError("");
    setSubmitting(true);
    try {
      const pUom = form.purchase_uom.trim() || null;
      const pFactor = pUom
        ? pUom.toLowerCase() === form.base_uom.trim().toLowerCase()
          ? "1.000000"
          : String(Number(form.purchase_uom_factor))
        : null;
      const sUom = form.sales_uom.trim() || null;
      const sFactor = sUom
        ? sUom.toLowerCase() === form.base_uom.trim().toLowerCase()
          ? "1.000000"
          : String(Number(form.sales_uom_factor))
        : null;

      const payload = {
        sku: form.sku.trim(),
        name: form.name.trim(),
        description: form.description.trim() || null,
        category_id: form.category_id || null,
        barcode: form.barcode.trim() || null,
        item_type: form.item_type,
        base_uom: form.base_uom.trim(),
        purchase_uom: pUom,
        purchase_uom_factor: pFactor,
        default_purchase_uom: form.default_purchase_uom.trim() || pUom || form.base_uom.trim(),
        sales_uom: sUom,
        sales_uom_factor: sFactor,
        default_sales_uom: form.default_sales_uom.trim() || sUom || form.base_uom.trim(),
        hsn_sac_code: form.hsn_sac_code.trim() || null,
        gst_rate: String(Number(form.gst_rate || 0)),
        cess_rate: String(Number(form.cess_rate || 0)),
        is_tax_inclusive: Boolean(form.is_tax_inclusive),
        default_purchase_price: String(Number(form.default_purchase_price || 0)),
        default_sale_price: String(Number(form.default_sale_price || 0)),
        mrp: form.mrp.trim() ? String(Number(form.mrp)) : null,
        min_stock_level: String(Number(form.min_stock_level || 0)),
        max_stock_level: form.max_stock_level.trim() ? String(Number(form.max_stock_level)) : null,
        reorder_qty: String(Number(form.reorder_qty || 0)),
        track_batch: form.item_type === "goods" ? Boolean(form.track_batch) : false,
        track_expiry: form.item_type === "goods" ? Boolean(form.track_expiry) : false,
        near_expiry_alert_days: Number(form.near_expiry_alert_days || 30),
        is_active: Boolean(form.is_active),
        opening_stock:
          form.include_opening_stock && form.item_type === "goods"
            ? {
                quantity: String(Number(form.opening_quantity)),
                effective_date: form.opening_effective_date,
                unit_cost: String(effectiveOpenCost),
                reference: form.opening_reference.trim() || null,
                batch_number: form.opening_batch_number.trim() || null,
                expiry_date: form.opening_expiry_date || null,
              }
            : null,
      };
      await onSave(payload);
      onClose();
    } catch (err) {
      setError(err?.message || "Failed to save product.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Add Product Wizard">
      <div className="modal-panel" style={{ maxWidth: 820 }}>
        <div className="modal-header">
          <div>
            <h3 style={{ margin: 0, display: "flex", alignItems: "center", gap: 8 }}>
              <Layers size={18} />
              Guided Add Product Wizard
            </h3>
            <div style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginTop: 2 }}>
              Step {step + 1} of {STEPS.length}: {STEPS[step]}
            </div>
          </div>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onClose} aria-label="Close wizard">
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          <div className="wizard-steps">
            {STEPS.map((label, idx) => (
              <button
                key={label}
                type="button"
                className={`wizard-step-pill${idx === step ? " active" : ""}${idx < step ? " completed" : ""}`}
                onClick={() => {
                  if (idx < step) {
                    setError("");
                    setStep(idx);
                  }
                }}
              >
                <span className="num">{idx + 1}.</span> {label}
              </button>
            ))}
          </div>

          {error && (
            <div className="alert alert-error">
              <AlertCircle size={16} />
              <span>{error}</span>
            </div>
          )}

          {step === 0 && (
            <div className="wizard-grid">
              <div className="field">
                <label htmlFor="wiz-sku">SKU *</label>
                <input
                  id="wiz-sku"
                  className="input"
                  value={form.sku}
                  onChange={(e) => setField("sku", e.target.value)}
                  placeholder="e.g. HERB-METRI-250"
                />
              </div>

              <div className="field">
                <label htmlFor="wiz-name">Product Name *</label>
                <input
                  id="wiz-name"
                  className="input"
                  value={form.name}
                  onChange={(e) => setField("name", e.target.value)}
                  placeholder="e.g. Tata Metri (250 Gm)"
                />
              </div>

              <div className="field">
                <label htmlFor="wiz-category">Category</label>
                <select
                  id="wiz-category"
                  className="select"
                  value={form.category_id}
                  onChange={(e) => setField("category_id", e.target.value)}
                >
                  <option value="">Uncategorized</option>
                  {(categories || []).map((cat) => (
                    <option key={cat.id} value={cat.id}>
                      {cat.name}
                    </option>
                  ))}
                </select>
              </div>

              <div className="field">
                <label htmlFor="wiz-hsn">HSN / SAC Code</label>
                <input
                  id="wiz-hsn"
                  className="input"
                  value={form.hsn_sac_code}
                  onChange={(e) => setField("hsn_sac_code", e.target.value)}
                  placeholder="e.g. 38089390"
                />
              </div>

              <div className="field">
                <label htmlFor="wiz-barcode">Barcode (Optional)</label>
                <input
                  id="wiz-barcode"
                  className="input"
                  value={form.barcode}
                  onChange={(e) => setField("barcode", e.target.value)}
                  placeholder="EAN / UPC"
                />
              </div>

              <div className="field">
                <label htmlFor="wiz-type">Item Type</label>
                <select
                  id="wiz-type"
                  className="select"
                  value={form.item_type}
                  onChange={(e) => setField("item_type", e.target.value)}
                >
                  <option value="goods">Physical Goods</option>
                  <option value="service">Service Item</option>
                </select>
              </div>

              <div className="field" style={{ gridColumn: "1 / -1" }}>
                <label htmlFor="wiz-desc">Description</label>
                <input
                  id="wiz-desc"
                  className="input"
                  value={form.description}
                  onChange={(e) => setField("description", e.target.value)}
                  placeholder="Pack details, manufacturer, or dosage notes"
                />
              </div>

              {form.item_type === "goods" && (
                <div style={{ gridColumn: "1 / -1", display: "flex", flexWrap: "wrap", gap: 18, paddingTop: 4 }}>
                  <label style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer" }}>
                    <input
                      type="checkbox"
                      checked={form.track_batch}
                      onChange={(e) => {
                        const checked = e.target.checked;
                        setForm((prev) => ({
                          ...prev,
                          track_batch: checked,
                          track_expiry: checked ? prev.track_expiry : false,
                        }));
                      }}
                    />
                    Enable Batch Tracking
                  </label>

                  <label style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer" }}>
                    <input
                      type="checkbox"
                      checked={form.track_expiry}
                      onChange={(e) => {
                        const checked = e.target.checked;
                        setForm((prev) => ({
                          ...prev,
                          track_batch: checked ? true : prev.track_batch,
                          track_expiry: checked,
                        }));
                      }}
                    />
                    Enable Expiry Tracking (requires batches)
                  </label>
                </div>
              )}
            </div>
          )}

          {step === 1 && (
            <div className="wizard-grid">
              <div className="field">
                <label htmlFor="wiz-base-uom">Base Inventory Unit *</label>
                <input
                  id="wiz-base-uom"
                  className="input"
                  value={form.base_uom}
                  onChange={(e) => setField("base_uom", e.target.value)}
                  placeholder="e.g. Bottle, Packet, Kg, NOS"
                />
              </div>

              <div className="field">
                <label htmlFor="wiz-alert-days">Near-Expiry Alert Window (Days)</label>
                <input
                  id="wiz-alert-days"
                  type="number"
                  min="1"
                  max="365"
                  className="input"
                  value={form.near_expiry_alert_days}
                  onChange={(e) => setField("near_expiry_alert_days", e.target.value)}
                />
              </div>

              <div className="field">
                <label htmlFor="wiz-p-uom">Purchase Unit (Optional)</label>
                <input
                  id="wiz-p-uom"
                  className="input"
                  value={form.purchase_uom}
                  onChange={(e) => setField("purchase_uom", e.target.value)}
                  placeholder="e.g. Box, Case, Bag"
                />
              </div>

              <div className="field">
                <label htmlFor="wiz-p-factor">1 Purchase Unit = Base Units</label>
                <input
                  id="wiz-p-factor"
                  type="number"
                  step="0.001"
                  min="0"
                  className="input"
                  value={form.purchase_uom_factor}
                  onChange={(e) => setField("purchase_uom_factor", e.target.value)}
                  placeholder="e.g. 10"
                />
              </div>

              <div className="field">
                <label htmlFor="wiz-s-uom">Sales Unit (Optional)</label>
                <input
                  id="wiz-s-uom"
                  className="input"
                  value={form.sales_uom}
                  onChange={(e) => setField("sales_uom", e.target.value)}
                  placeholder="e.g. Packet, Bottle"
                />
              </div>

              <div className="field">
                <label htmlFor="wiz-s-factor">1 Sales Unit = Base Units</label>
                <input
                  id="wiz-s-factor"
                  type="number"
                  step="0.001"
                  min="0"
                  className="input"
                  value={form.sales_uom_factor}
                  onChange={(e) => setField("sales_uom_factor", e.target.value)}
                  placeholder="e.g. 1"
                />
              </div>
            </div>
          )}

          {step === 2 && (
            <div className="wizard-grid">
              <div className="field">
                <label htmlFor="wiz-pprice">Default Purchase Price (₹)</label>
                <input
                  id="wiz-pprice"
                  type="number"
                  step="0.01"
                  min="0"
                  className="input"
                  value={form.default_purchase_price}
                  onChange={(e) => setField("default_purchase_price", e.target.value)}
                />
              </div>

              <div className="field">
                <label htmlFor="wiz-sprice">Selling Price (₹)</label>
                <input
                  id="wiz-sprice"
                  type="number"
                  step="0.01"
                  min="0"
                  className="input"
                  value={form.default_sale_price}
                  onChange={(e) => setField("default_sale_price", e.target.value)}
                />
              </div>

              <div className="field">
                <label htmlFor="wiz-mrp">MRP (Optional)</label>
                <input
                  id="wiz-mrp"
                  type="number"
                  step="0.01"
                  min="0"
                  className="input"
                  value={form.mrp}
                  onChange={(e) => setField("mrp", e.target.value)}
                />
              </div>

              <div className="field">
                <label htmlFor="wiz-gst">GST Rate (%)</label>
                <input
                  id="wiz-gst"
                  type="number"
                  step="0.01"
                  min="0"
                  max="100"
                  className="input"
                  value={form.gst_rate}
                  onChange={(e) => setField("gst_rate", e.target.value)}
                />
              </div>

              <div className="field">
                <label htmlFor="wiz-taxmode">Tax Mode</label>
                <select
                  id="wiz-taxmode"
                  className="select"
                  value={form.is_tax_inclusive ? "inclusive" : "exclusive"}
                  onChange={(e) => setField("is_tax_inclusive", e.target.value === "inclusive")}
                >
                  <option value="exclusive">Tax Exclusive (GST added on top)</option>
                  <option value="inclusive">Tax Inclusive (GST included in rate)</option>
                </select>
              </div>

              <div className="field">
                <label htmlFor="wiz-minstock">Minimum Stock Alert Level ({form.base_uom || "units"})</label>
                <input
                  id="wiz-minstock"
                  type="number"
                  step="0.001"
                  min="0"
                  className="input"
                  value={form.min_stock_level}
                  onChange={(e) => setField("min_stock_level", e.target.value)}
                />
              </div>

              <div className="field">
                <label htmlFor="wiz-maxstock">Maximum Stock Level (Optional)</label>
                <input
                  id="wiz-maxstock"
                  type="number"
                  step="0.001"
                  min="0"
                  className="input"
                  value={form.max_stock_level}
                  onChange={(e) => setField("max_stock_level", e.target.value)}
                />
              </div>

              <div className="field">
                <label htmlFor="wiz-reorder">Suggested Reorder Qty</label>
                <input
                  id="wiz-reorder"
                  type="number"
                  step="0.001"
                  min="0"
                  className="input"
                  value={form.reorder_qty}
                  onChange={(e) => setField("reorder_qty", e.target.value)}
                />
              </div>
            </div>
          )}

          {step === 3 && (
            <div style={{ display: "grid", gap: 12 }}>
              {form.item_type === "service" ? (
                <div className="empty-state">
                  Service items do not track physical opening stock. Click Next to review and save.
                </div>
              ) : (
                <>
                  <label
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: 10,
                      padding: "10px 12px",
                      border: "1px solid var(--border-subtle)",
                      borderRadius: "var(--radius-sm)",
                      background: "#F8FAFC",
                      cursor: "pointer",
                      fontWeight: 600,
                    }}
                  >
                    <input
                      type="checkbox"
                      checked={form.include_opening_stock}
                      onChange={(e) => setField("include_opening_stock", e.target.checked)}
                    />
                    Record initial opening stock now (optional — leave unchecked to save with 0.000 stock)
                  </label>

                  {form.include_opening_stock && (
                    <div className="wizard-grid">
                      <div className="field">
                        <label htmlFor="wiz-open-qty">Opening Quantity ({form.base_uom}) *</label>
                        <input
                          id="wiz-open-qty"
                          type="number"
                          step="0.001"
                          min="0.001"
                          className="input"
                          value={form.opening_quantity}
                          onChange={(e) => setField("opening_quantity", e.target.value)}
                          placeholder="e.g. 25"
                        />
                      </div>

                      <div className="field">
                        <label htmlFor="wiz-open-date">Effective Date *</label>
                        <input
                          id="wiz-open-date"
                          type="date"
                          className="input"
                          value={form.opening_effective_date}
                          onChange={(e) => setField("opening_effective_date", e.target.value)}
                        />
                      </div>

                      <div className="field">
                        <label htmlFor="wiz-open-cost">Opening Unit Cost (₹ per {form.base_uom}) *</label>
                        <input
                          id="wiz-open-cost"
                          type="number"
                          step="0.0001"
                          min="0"
                          className="input"
                          value={form.opening_unit_cost}
                          onChange={(e) => setField("opening_unit_cost", e.target.value)}
                        />
                      </div>

                      <div className="field">
                        <label htmlFor="wiz-open-ref">Reference / Voucher Note</label>
                        <input
                          id="wiz-open-ref"
                          className="input"
                          value={form.opening_reference}
                          onChange={(e) => setField("opening_reference", e.target.value)}
                          placeholder={`Defaults to OPEN-${form.sku.trim().toUpperCase() || "SKU"}`}
                        />
                      </div>

                      {(form.track_batch || form.track_expiry) && (
                        <>
                          <div className="field">
                            <label htmlFor="wiz-open-batch">Initial Batch Number {form.track_batch ? "*" : ""}</label>
                            <input
                              id="wiz-open-batch"
                              className="input"
                              value={form.opening_batch_number}
                              onChange={(e) => setField("opening_batch_number", e.target.value)}
                              placeholder="e.g. OPEN-B01"
                            />
                          </div>

                          <div className="field">
                            <label htmlFor="wiz-open-expiry">Batch Expiry Date {form.track_expiry ? "*" : ""}</label>
                            <input
                              id="wiz-open-expiry"
                              type="date"
                              className="input"
                              value={form.opening_expiry_date}
                              onChange={(e) => setField("opening_expiry_date", e.target.value)}
                            />
                          </div>
                        </>
                      )}

                      <div
                        style={{
                          gridColumn: "1 / -1",
                          fontSize: "0.8rem",
                          color: "var(--text-secondary)",
                          background: "#F8FAFC",
                          border: "1px solid var(--border-subtle)",
                          borderRadius: "var(--radius-sm)",
                          padding: "8px 12px",
                        }}
                      >
                        Estimated Opening Valuation: <strong>₹{formatPrice(estimatedOpeningValue)}</strong>{" "}
                        (posts immutable OPENING_STOCK movement and balanced Inventory vs Owner Capital GL entry).
                      </div>
                    </div>
                  )}
                </>
              )}
            </div>
          )}

          {step === 4 && (
            <div className="detail-grid">
              <div className="detail-item">
                <div className="detail-label">SKU &amp; Product Name</div>
                <div className="detail-value">
                  <strong className="num">{form.sku.trim().toUpperCase()}</strong> — {form.name.trim()}
                </div>
              </div>
              <div className="detail-item">
                <div className="detail-label">Category &amp; HSN</div>
                <div className="detail-value">
                  {selectedCategory?.name || "Uncategorized"} · HSN {form.hsn_sac_code.trim() || "—"}
                </div>
              </div>
              <div className="detail-item">
                <div className="detail-label">Units &amp; Conversions</div>
                <div className="detail-value">
                  Base: {form.base_uom}
                  {form.purchase_uom ? ` · Buy: 1 ${form.purchase_uom} = ${form.purchase_uom_factor || 1} ${form.base_uom}` : ""}
                  {form.sales_uom ? ` · Sell: 1 ${form.sales_uom} = ${form.sales_uom_factor || 1} ${form.base_uom}` : ""}
                </div>
              </div>
              <div className="detail-item">
                <div className="detail-label">Pricing &amp; GST</div>
                <div className="detail-value num">
                  Buy ₹{formatPrice(form.default_purchase_price)} · Sell ₹{formatPrice(form.default_sale_price)} ·{" "}
                  {Number(form.gst_rate || 0).toFixed(2)}% ({form.is_tax_inclusive ? "Inclusive" : "Exclusive"})
                </div>
              </div>
              <div className="detail-item">
                <div className="detail-label">Batch &amp; Expiry Tracking</div>
                <div className="detail-value">
                  {form.track_batch ? "Batch Enabled" : "No Batches"} ·{" "}
                  {form.track_expiry ? `Expiry Tracked (${form.near_expiry_alert_days}d alert)` : "No Expiry Tracking"}
                </div>
              </div>
              <div className="detail-item">
                <div className="detail-label">Initial Opening Stock</div>
                <div className="detail-value num">
                  {form.include_opening_stock && form.item_type === "goods" ? (
                    <span>
                      {formatQuantity(form.opening_quantity)} {form.base_uom} @ ₹{formatPrice(effectiveOpenCost)} ={" "}
                      <strong>₹{formatPrice(estimatedOpeningValue)}</strong> ({form.opening_effective_date})
                    </span>
                  ) : (
                    "0.000 (Zero Opening Stock)"
                  )}
                </div>
              </div>
            </div>
          )}
        </div>

        <div className="modal-footer">
          <div style={{ display: "flex", gap: 8 }}>
            <button type="button" className="btn btn-secondary" onClick={onClose}>
              Cancel
            </button>
            {step > 0 && (
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => {
                  setError("");
                  setStep((s) => Math.max(0, s - 1));
                }}
              >
                <ChevronLeft size={15} />
                Back
              </button>
            )}
          </div>

          {step < STEPS.length - 1 ? (
            <button type="button" className="btn btn-primary" onClick={handleNext}>
              Next Step
              <ChevronRight size={15} />
            </button>
          ) : (
            <button type="button" className="btn btn-primary" disabled={submitting} onClick={handleFinish}>
              <CheckCircle2 size={15} />
              {submitting ? "Saving Product..." : "Confirm & Save Product"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

