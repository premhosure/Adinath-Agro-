import { useEffect, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, ChevronLeft, ChevronRight, Layers, X } from "lucide-react";
import { formatPrice, formatQuantity } from "../../utils/formatters";
import {
  WIZARD_STEPS,
  buildInitialWizard,
  resolveWizardStepTransition,
  validateWizardStep,
} from "../../utils/inventoryHelpers";

const STEPS = WIZARD_STEPS;

export default function AddProductWizardModal({ isOpen, onClose, onSave, categories }) {
  const [step, setStep] = useState(0);
  const [form, setForm] = useState(() => buildInitialWizard(categories));
  const [error, setError] = useState("");
  const [fieldErrors, setFieldErrors] = useState({});
  const [submitting, setSubmitting] = useState(false);
  const wasOpenRef = useRef(false);
  const submitLockRef = useRef(false);
  const bodyRef = useRef(null);

  useEffect(() => {
    const justOpened = isOpen && !wasOpenRef.current;
    wasOpenRef.current = isOpen;
    if (justOpened) {
      setStep(0);
      setError("");
      setFieldErrors({});
      setForm(buildInitialWizard(categories));
      return;
    }
    if (isOpen && categories?.length > 0) {
      setForm((prev) => (prev.category_id ? prev : { ...prev, category_id: categories[0].id }));
    }
  }, [isOpen, categories]);

  if (!isOpen) return null;

  const setField = (key, val) => {
    setForm((prev) => ({ ...prev, [key]: val }));
    setFieldErrors((prev) => {
      if (!prev[key]) return prev;
      const next = { ...prev };
      delete next[key];
      return next;
    });
    if (error) setError("");
  };

  const effectiveOpenCost =
    form.opening_unit_cost.trim() !== ""
      ? Number(form.opening_unit_cost || 0)
      : Number(form.default_purchase_price || 0);
  const estimatedOpeningValue =
    form.include_opening_stock && form.item_type === "goods"
      ? Number(form.opening_quantity || 0) * effectiveOpenCost
      : 0;

  const selectedCategory = (categories || []).find((c) => c.id === form.category_id);

  function goToStep(targetIdx) {
    const res = resolveWizardStepTransition(step, targetIdx, form);
    setStep(res.nextStep);
    setError(res.error);
    setFieldErrors(res.fieldErrors || {});
    if (res.allowed && res.nextStep === 3 && form.opening_unit_cost.trim() === "") {
      setForm((prev) => ({
        ...prev,
        opening_unit_cost: String(prev.default_purchase_price || "0.00"),
      }));
    }
    if (!res.allowed && bodyRef.current) {
      bodyRef.current.scrollTo({ top: 0, behavior: "smooth" });
    }
  }

  function handleNext() {
    goToStep(Math.min(STEPS.length - 1, step + 1));
  }

  function handlePrevious() {
    setError("");
    setFieldErrors({});
    setStep((s) => Math.max(0, s - 1));
  }

  async function handleFinish() {
    if (submitLockRef.current) return;
    for (let i = 0; i <= 3; i += 1) {
      const check = validateWizardStep(i, form);
      if (check.error) {
        setStep(i);
        setError(check.error);
        setFieldErrors(check.fieldErrors || {});
        if (bodyRef.current) bodyRef.current.scrollTo({ top: 0, behavior: "smooth" });
        return;
      }
    }
    submitLockRef.current = true;
    setError("");
    setFieldErrors({});
    setSubmitting(true);
    try {
      const baseUom = form.base_uom.trim();
      const pUom = form.purchase_uom.trim() || null;
      const pFactor = pUom
        ? pUom.toLowerCase() === baseUom.toLowerCase()
          ? "1.000000"
          : String(Number(form.purchase_uom_factor))
        : null;
      const sUom = form.sales_uom.trim() || null;
      const sFactor = sUom
        ? sUom.toLowerCase() === baseUom.toLowerCase()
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
        base_uom: baseUom,
        purchase_uom: pUom,
        purchase_uom_factor: pFactor,
        default_purchase_uom: form.default_purchase_uom.trim() || pUom || baseUom,
        sales_uom: sUom,
        sales_uom_factor: sFactor,
        default_sales_uom: form.default_sales_uom.trim() || sUom || baseUom,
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
      if (bodyRef.current) bodyRef.current.scrollTo({ top: 0, behavior: "smooth" });
    } finally {
      submitLockRef.current = false;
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

        <div className="modal-body" ref={bodyRef}>
          <div className="wizard-steps" role="tablist" aria-label="Product Wizard Steps">
            {STEPS.map((label, idx) => (
              <button
                key={label}
                type="button"
                role="tab"
                aria-selected={idx === step}
                className={`wizard-step-pill${idx === step ? " active" : ""}${idx < step ? " completed" : ""}`}
                onClick={() => goToStep(idx)}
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
                  className={`input${fieldErrors.sku ? " input-error" : ""}`}
                  value={form.sku}
                  onChange={(e) => setField("sku", e.target.value)}
                  placeholder="e.g. HERB-METRI-250"
                />
                {fieldErrors.sku && <div className="field-error-text">{fieldErrors.sku}</div>}
              </div>

              <div className="field">
                <label htmlFor="wiz-name">Product Name *</label>
                <input
                  id="wiz-name"
                  className={`input${fieldErrors.name ? " input-error" : ""}`}
                  value={form.name}
                  onChange={(e) => setField("name", e.target.value)}
                  placeholder="e.g. Tata Metri (250 Gm)"
                />
                {fieldErrors.name && <div className="field-error-text">{fieldErrors.name}</div>}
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
                  className={`input${fieldErrors.base_uom ? " input-error" : ""}`}
                  value={form.base_uom}
                  onChange={(e) => setField("base_uom", e.target.value)}
                  placeholder="e.g. Bottle, Packet, Kg, NOS"
                />
                {fieldErrors.base_uom && <div className="field-error-text">{fieldErrors.base_uom}</div>}
              </div>

              <div className="field">
                <label htmlFor="wiz-alert-days">Near-Expiry Alert Window (Days)</label>
                <input
                  id="wiz-alert-days"
                  type="number"
                  min="1"
                  max="365"
                  className={`input${fieldErrors.near_expiry_alert_days ? " input-error" : ""}`}
                  value={form.near_expiry_alert_days}
                  onChange={(e) => setField("near_expiry_alert_days", e.target.value)}
                />
                {fieldErrors.near_expiry_alert_days && (
                  <div className="field-error-text">{fieldErrors.near_expiry_alert_days}</div>
                )}
              </div>

              <div className="field">
                <label htmlFor="wiz-p-uom">Purchase Unit (Optional)</label>
                <input
                  id="wiz-p-uom"
                  className={`input${fieldErrors.purchase_uom ? " input-error" : ""}`}
                  value={form.purchase_uom}
                  onChange={(e) => {
                    const nextVal = e.target.value;
                    setForm((prev) => ({
                      ...prev,
                      purchase_uom: nextVal,
                      purchase_uom_factor:
                        nextVal.trim() &&
                        nextVal.trim().toLowerCase() === prev.base_uom.trim().toLowerCase() &&
                        !prev.purchase_uom_factor.trim()
                          ? "1"
                          : prev.purchase_uom_factor,
                    }));
                    setFieldErrors((prev) => {
                      const next = { ...prev };
                      delete next.purchase_uom;
                      delete next.purchase_uom_factor;
                      return next;
                    });
                    if (error) setError("");
                  }}
                  placeholder="e.g. Box, Case, Bag"
                />
                {fieldErrors.purchase_uom && <div className="field-error-text">{fieldErrors.purchase_uom}</div>}
              </div>

              <div className="field">
                <label htmlFor="wiz-p-factor">1 Purchase Unit = Base Units</label>
                <input
                  id="wiz-p-factor"
                  type="number"
                  step="0.001"
                  min="0"
                  className={`input${fieldErrors.purchase_uom_factor ? " input-error" : ""}`}
                  value={form.purchase_uom_factor}
                  onChange={(e) => setField("purchase_uom_factor", e.target.value)}
                  placeholder="e.g. 10"
                />
                {fieldErrors.purchase_uom_factor && (
                  <div className="field-error-text">{fieldErrors.purchase_uom_factor}</div>
                )}
              </div>

              <div className="field">
                <label htmlFor="wiz-s-uom">Sales Unit (Optional)</label>
                <input
                  id="wiz-s-uom"
                  className={`input${fieldErrors.sales_uom ? " input-error" : ""}`}
                  value={form.sales_uom}
                  onChange={(e) => {
                    const nextVal = e.target.value;
                    setForm((prev) => ({
                      ...prev,
                      sales_uom: nextVal,
                      sales_uom_factor:
                        nextVal.trim() &&
                        nextVal.trim().toLowerCase() === prev.base_uom.trim().toLowerCase() &&
                        !prev.sales_uom_factor.trim()
                          ? "1"
                          : prev.sales_uom_factor,
                    }));
                    setFieldErrors((prev) => {
                      const next = { ...prev };
                      delete next.sales_uom;
                      delete next.sales_uom_factor;
                      return next;
                    });
                    if (error) setError("");
                  }}
                  placeholder="e.g. Packet, Bottle"
                />
                {fieldErrors.sales_uom && <div className="field-error-text">{fieldErrors.sales_uom}</div>}
              </div>

              <div className="field">
                <label htmlFor="wiz-s-factor">1 Sales Unit = Base Units</label>
                <input
                  id="wiz-s-factor"
                  type="number"
                  step="0.001"
                  min="0"
                  className={`input${fieldErrors.sales_uom_factor ? " input-error" : ""}`}
                  value={form.sales_uom_factor}
                  onChange={(e) => setField("sales_uom_factor", e.target.value)}
                  placeholder="e.g. 1"
                />
                {fieldErrors.sales_uom_factor && (
                  <div className="field-error-text">{fieldErrors.sales_uom_factor}</div>
                )}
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
                  className={`input${fieldErrors.default_purchase_price ? " input-error" : ""}`}
                  value={form.default_purchase_price}
                  onChange={(e) => setField("default_purchase_price", e.target.value)}
                />
                {fieldErrors.default_purchase_price && (
                  <div className="field-error-text">{fieldErrors.default_purchase_price}</div>
                )}
              </div>

              <div className="field">
                <label htmlFor="wiz-sprice">Selling Price (₹)</label>
                <input
                  id="wiz-sprice"
                  type="number"
                  step="0.01"
                  min="0"
                  className={`input${fieldErrors.default_sale_price ? " input-error" : ""}`}
                  value={form.default_sale_price}
                  onChange={(e) => setField("default_sale_price", e.target.value)}
                />
                {fieldErrors.default_sale_price && (
                  <div className="field-error-text">{fieldErrors.default_sale_price}</div>
                )}
              </div>

              <div className="field">
                <label htmlFor="wiz-mrp">MRP (Optional)</label>
                <input
                  id="wiz-mrp"
                  type="number"
                  step="0.01"
                  min="0"
                  className={`input${fieldErrors.mrp ? " input-error" : ""}`}
                  value={form.mrp}
                  onChange={(e) => setField("mrp", e.target.value)}
                />
                {fieldErrors.mrp && <div className="field-error-text">{fieldErrors.mrp}</div>}
              </div>

              <div className="field">
                <label htmlFor="wiz-gst">GST Rate (%)</label>
                <input
                  id="wiz-gst"
                  type="number"
                  step="0.01"
                  min="0"
                  max="100"
                  className={`input${fieldErrors.gst_rate ? " input-error" : ""}`}
                  value={form.gst_rate}
                  onChange={(e) => setField("gst_rate", e.target.value)}
                />
                {fieldErrors.gst_rate && <div className="field-error-text">{fieldErrors.gst_rate}</div>}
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
                  className={`input${fieldErrors.min_stock_level ? " input-error" : ""}`}
                  value={form.min_stock_level}
                  onChange={(e) => setField("min_stock_level", e.target.value)}
                />
                {fieldErrors.min_stock_level && (
                  <div className="field-error-text">{fieldErrors.min_stock_level}</div>
                )}
              </div>

              <div className="field">
                <label htmlFor="wiz-maxstock">Maximum Stock Level (Optional)</label>
                <input
                  id="wiz-maxstock"
                  type="number"
                  step="0.001"
                  min="0"
                  className={`input${fieldErrors.max_stock_level ? " input-error" : ""}`}
                  value={form.max_stock_level}
                  onChange={(e) => setField("max_stock_level", e.target.value)}
                />
                {fieldErrors.max_stock_level && (
                  <div className="field-error-text">{fieldErrors.max_stock_level}</div>
                )}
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
                          className={`input${fieldErrors.opening_quantity ? " input-error" : ""}`}
                          value={form.opening_quantity}
                          onChange={(e) => setField("opening_quantity", e.target.value)}
                          placeholder="e.g. 25"
                        />
                        {fieldErrors.opening_quantity && (
                          <div className="field-error-text">{fieldErrors.opening_quantity}</div>
                        )}
                      </div>

                      <div className="field">
                        <label htmlFor="wiz-open-date">Effective Date *</label>
                        <input
                          id="wiz-open-date"
                          type="date"
                          className={`input${fieldErrors.opening_effective_date ? " input-error" : ""}`}
                          value={form.opening_effective_date}
                          onChange={(e) => setField("opening_effective_date", e.target.value)}
                        />
                        {fieldErrors.opening_effective_date && (
                          <div className="field-error-text">{fieldErrors.opening_effective_date}</div>
                        )}
                      </div>

                      <div className="field">
                        <label htmlFor="wiz-open-cost">Opening Unit Cost (₹ per {form.base_uom}) *</label>
                        <input
                          id="wiz-open-cost"
                          type="number"
                          step="0.0001"
                          min="0"
                          className={`input${fieldErrors.opening_unit_cost ? " input-error" : ""}`}
                          value={form.opening_unit_cost}
                          onChange={(e) => setField("opening_unit_cost", e.target.value)}
                        />
                        {fieldErrors.opening_unit_cost && (
                          <div className="field-error-text">{fieldErrors.opening_unit_cost}</div>
                        )}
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
                              className={`input${fieldErrors.opening_batch_number ? " input-error" : ""}`}
                              value={form.opening_batch_number}
                              onChange={(e) => setField("opening_batch_number", e.target.value)}
                              placeholder="e.g. OPEN-B01"
                            />
                            {fieldErrors.opening_batch_number && (
                              <div className="field-error-text">{fieldErrors.opening_batch_number}</div>
                            )}
                          </div>

                          <div className="field">
                            <label htmlFor="wiz-open-expiry">Batch Expiry Date {form.track_expiry ? "*" : ""}</label>
                            <input
                              id="wiz-open-expiry"
                              type="date"
                              className={`input${fieldErrors.opening_expiry_date ? " input-error" : ""}`}
                              value={form.opening_expiry_date}
                              onChange={(e) => setField("opening_expiry_date", e.target.value)}
                            />
                            {fieldErrors.opening_expiry_date && (
                              <div className="field-error-text">{fieldErrors.opening_expiry_date}</div>
                            )}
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
                onClick={handlePrevious}
              >
                <ChevronLeft size={15} />
                Previous
              </button>
            )}
          </div>

          {step < STEPS.length - 1 ? (
            <button type="button" className="btn btn-primary" onClick={handleNext}>
              Next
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

