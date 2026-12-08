import { useEffect, useState } from "react";
import { AlertCircle, X } from "lucide-react";

const INITIAL_FORM = {
  sku: "",
  name: "",
  description: "",
  category_id: "",
  barcode: "",
  item_type: "goods",
  base_uom: "bag",
  purchase_uom: "",
  purchase_uom_factor: "",
  sales_uom: "",
  sales_uom_factor: "",
  default_purchase_uom: "",
  default_sales_uom: "",
  hsn_sac_code: "",
  gst_rate: "5.00",
  cess_rate: "0.00",
  is_tax_inclusive: false,
  default_purchase_price: "0.00",
  default_sale_price: "0.00",
  mrp: "",
  min_stock_level: "0",
  max_stock_level: "",
  reorder_qty: "0",
  price_change_reason: "",
  track_batch: false,
  track_expiry: false,
  near_expiry_alert_days: "30",
  is_active: true,
};

function validateForm(form) {
  if (!form.sku.trim()) return "SKU is required.";
  if (!form.name.trim()) return "Product name is required.";
  if (!form.base_uom.trim()) return "Base unit is required.";

  const purchasePrice = Number(form.default_purchase_price);
  const salePrice = Number(form.default_sale_price);
  const gstRate = Number(form.gst_rate);
  const cessRate = Number(form.cess_rate || 0);
  const minStock = Number(form.min_stock_level);
  const hasMax = form.max_stock_level.trim() !== "";
  const maxStock = hasMax ? Number(form.max_stock_level) : null;

  if (!Number.isFinite(purchasePrice) || purchasePrice < 0) {
    return "Purchase price must be 0 or greater.";
  }
  if (!Number.isFinite(salePrice) || salePrice < 0) {
    return "Selling price must be 0 or greater.";
  }
  if (form.mrp.trim() !== "" && (!Number.isFinite(Number(form.mrp)) || Number(form.mrp) < 0)) {
    return "MRP must be 0 or greater.";
  }
  if (!Number.isFinite(gstRate) || gstRate < 0 || gstRate > 100) {
    return "GST rate must be between 0 and 100.";
  }
  if (!Number.isFinite(cessRate) || cessRate < 0 || cessRate > 100) {
    return "Cess rate must be between 0 and 100.";
  }
  if (!Number.isFinite(minStock) || minStock < 0) {
    return "Minimum stock must be 0 or greater.";
  }
  if (hasMax && (!Number.isFinite(maxStock) || maxStock < minStock)) {
    return "Maximum stock cannot be less than minimum stock.";
  }
  if (form.track_expiry && !form.track_batch) {
    return "Batch tracking must be enabled when expiry tracking is enabled.";
  }

  const baseLower = form.base_uom.trim().toLowerCase();
  const pUom = form.purchase_uom.trim();
  const pFactorStr = form.purchase_uom_factor.trim();
  if (pUom) {
    if (pUom.toLowerCase() === baseLower) {
      if (pFactorStr && Number(pFactorStr) !== 1) {
        return "Purchase conversion factor must be 1 when purchase unit matches base unit.";
      }
    } else if (!pFactorStr || Number(pFactorStr) <= 0) {
      return "Purchase conversion factor (> 0) is required when purchase unit differs from base unit.";
    }
  } else if (pFactorStr) {
    return "Enter a purchase unit name alongside the purchase conversion factor.";
  }

  const sUom = form.sales_uom.trim();
  const sFactorStr = form.sales_uom_factor.trim();
  if (sUom) {
    if (sUom.toLowerCase() === baseLower) {
      if (sFactorStr && Number(sFactorStr) !== 1) {
        return "Sales conversion factor must be 1 when sales unit matches base unit.";
      }
    } else if (!sFactorStr || Number(sFactorStr) <= 0) {
      return "Sales conversion factor (> 0) is required when sales unit differs from base unit.";
    }
  } else if (sFactorStr) {
    return "Enter a sales unit name alongside the sales conversion factor.";
  }

  if (
    pUom &&
    sUom &&
    pUom.toLowerCase() === sUom.toLowerCase() &&
    Number(pFactorStr || 1) !== Number(sFactorStr || 1)
  ) {
    return "Purchase and sales conversion factors must match when using the same unit name.";
  }

  return "";
}

export default function ProductModal({
  isOpen,
  onClose,
  onSave,
  categories,
  product = null,
}) {
  const isEditing = Boolean(product);
  const [form, setForm] = useState(INITIAL_FORM);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!isOpen) return;
    setError("");
    if (product) {
      setForm({
        sku: product.sku || "",
        name: product.name || "",
        description: product.description || "",
        category_id: product.category_id || "",
        barcode: product.barcode || "",
        item_type: product.item_type || "goods",
        base_uom: product.base_uom || "pcs",
        purchase_uom: product.purchase_uom || "",
        purchase_uom_factor:
          product.purchase_uom_factor !== null && product.purchase_uom_factor !== undefined
            ? String(product.purchase_uom_factor)
            : "",
        sales_uom: product.sales_uom || "",
        sales_uom_factor:
          product.sales_uom_factor !== null && product.sales_uom_factor !== undefined
            ? String(product.sales_uom_factor)
            : "",
        default_purchase_uom: product.default_purchase_uom || "",
        default_sales_uom: product.default_sales_uom || "",
        hsn_sac_code: product.hsn_sac_code || "",
        gst_rate: String(product.gst_rate ?? "0.00"),
        cess_rate: String(product.cess_rate ?? "0.00"),
        is_tax_inclusive: Boolean(product.is_tax_inclusive),
        default_purchase_price: String(product.default_purchase_price ?? "0.00"),
        default_sale_price: String(product.default_sale_price ?? "0.00"),
        mrp: product.mrp !== null && product.mrp !== undefined ? String(product.mrp) : "",
        min_stock_level: String(product.min_stock_level ?? "0"),
        max_stock_level:
          product.max_stock_level !== null && product.max_stock_level !== undefined
            ? String(product.max_stock_level)
            : "",
        reorder_qty: String(product.reorder_qty ?? "0"),
        price_change_reason: "",
        track_batch: Boolean(product.track_batch),
        track_expiry: Boolean(product.track_expiry),
        near_expiry_alert_days: String(product.near_expiry_alert_days ?? "30"),
        is_active: Boolean(product.is_active),
      });
    } else {
      setForm(INITIAL_FORM);
    }
  }, [isOpen, product]);

  if (!isOpen) return null;

  function handleChange(event) {
    const { name, value, type, checked } = event.target;
    setForm((prev) => {
      if (name === "track_expiry" && checked) {
        return { ...prev, track_expiry: true, track_batch: true };
      }
      if (name === "track_batch" && !checked) {
        return { ...prev, track_batch: false, track_expiry: false };
      }
      if (name === "is_tax_inclusive") {
        return { ...prev, is_tax_inclusive: value === "inclusive" };
      }
      return {
        ...prev,
        [name]: type === "checkbox" ? checked : value,
      };
    });
  }

  async function handleSubmit(event) {
    event.preventDefault();
    const validationError = validateForm(form);
    if (validationError) {
      setError(validationError);
      return;
    }

    setError("");
    setSubmitting(true);

    const pUom = form.purchase_uom.trim() || null;
    const sUom = form.sales_uom.trim() || null;
    const baseClean = form.base_uom.trim();

    const payload = {
      sku: form.sku.trim(),
      barcode: form.barcode.trim() || null,
      name: form.name.trim(),
      description: form.description.trim() || null,
      category_id: form.category_id || null,
      item_type: form.item_type,
      base_uom: baseClean,
      purchase_uom: pUom,
      purchase_uom_factor: pUom ? form.purchase_uom_factor.trim() || "1" : null,
      sales_uom: sUom,
      sales_uom_factor: sUom ? form.sales_uom_factor.trim() || "1" : null,
      default_purchase_uom:
        form.default_purchase_uom.trim() || pUom || baseClean,
      default_sales_uom: form.default_sales_uom.trim() || sUom || baseClean,
      hsn_sac_code: form.hsn_sac_code.trim() || null,
      gst_rate: form.gst_rate === "" ? "0.00" : form.gst_rate,
      cess_rate: form.cess_rate === "" ? "0.00" : form.cess_rate,
      is_tax_inclusive: form.is_tax_inclusive,
      default_purchase_price:
        form.default_purchase_price === "" ? "0.00" : form.default_purchase_price,
      default_sale_price:
        form.default_sale_price === "" ? "0.00" : form.default_sale_price,
      mrp: form.mrp.trim() === "" ? null : form.mrp.trim(),
      min_stock_level: form.min_stock_level === "" ? "0" : form.min_stock_level,
      max_stock_level:
        form.max_stock_level.trim() === "" ? null : form.max_stock_level.trim(),
      reorder_qty: form.reorder_qty === "" ? "0" : form.reorder_qty,
      track_batch: form.track_batch,
      track_expiry: form.track_expiry,
      near_expiry_alert_days: Number(form.near_expiry_alert_days || 0),
      is_active: form.is_active,
    };

    if (isEditing && form.price_change_reason.trim()) {
      payload.price_change_reason = form.price_change_reason.trim();
    }

    try {
      await onSave(payload);
      onClose();
    } catch (err) {
      setError(err.message || "Unable to save product.");
    } finally {
      setSubmitting(false);
    }
  }

  const purchaseUnitOptions = Array.from(
    new Set([form.base_uom.trim(), form.purchase_uom.trim()].filter(Boolean))
  );
  const salesUnitOptions = Array.from(
    new Set([form.base_uom.trim(), form.sales_uom.trim()].filter(Boolean))
  );

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel">
        <div className="modal-header">
          <h3>{isEditing ? `Edit Product — ${product.sku}` : "Add New Product"}</h3>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={onClose}
            aria-label="Close modal"
          >
            <X size={16} />
          </button>
        </div>

        <form onSubmit={handleSubmit} noValidate>
          <div className="modal-body">
            {error && (
              <div className="alert alert-error">
                <AlertCircle size={16} />
                <span>{error}</span>
              </div>
            )}

            <div className="form-grid-2">
              <div className="field">
                <label htmlFor="prod-sku">SKU *</label>
                <input
                  id="prod-sku"
                  name="sku"
                  className="input"
                  value={form.sku}
                  onChange={handleChange}
                  placeholder="e.g. UREA-50KG"
                  required
                />
              </div>

              <div className="field">
                <label htmlFor="prod-name">Product Name *</label>
                <input
                  id="prod-name"
                  name="name"
                  className="input"
                  value={form.name}
                  onChange={handleChange}
                  placeholder="e.g. Neem Coated Urea 45 Kg"
                  required
                />
              </div>
            </div>

            <div className="field">
              <label htmlFor="prod-desc">Description</label>
              <textarea
                id="prod-desc"
                name="description"
                rows={2}
                className="textarea"
                value={form.description}
                onChange={handleChange}
                placeholder="Product grade, composition, usage instructions..."
              />
            </div>

            <div className="form-grid-3">
              <div className="field">
                <label htmlFor="prod-category">Category</label>
                <select
                  id="prod-category"
                  name="category_id"
                  className="select"
                  value={form.category_id}
                  onChange={handleChange}
                >
                  <option value="">Uncategorized</option>
                  {categories.map((cat) => (
                    <option key={cat.id} value={cat.id}>
                      {cat.name}
                      {cat.is_active ? "" : " (Inactive)"}
                    </option>
                  ))}
                </select>
              </div>

              <div className="field">
                <label htmlFor="prod-type">Item Type *</label>
                <select
                  id="prod-type"
                  name="item_type"
                  className="select"
                  value={form.item_type}
                  onChange={handleChange}
                >
                  <option value="goods">Goods (Stocked)</option>
                  <option value="service">Service</option>
                </select>
              </div>

              <div className="field">
                <label htmlFor="prod-uom">Base Inventory Unit *</label>
                <input
                  id="prod-uom"
                  name="base_uom"
                  className="input"
                  value={form.base_uom}
                  onChange={handleChange}
                  placeholder="bag / kg / litre / pcs"
                  required
                />
              </div>
            </div>

            <div className="form-grid-2">
              <div className="form-grid-2">
                <div className="field">
                  <label htmlFor="prod-purchase-uom">Purchase Unit (Optional)</label>
                  <input
                    id="prod-purchase-uom"
                    name="purchase_uom"
                    className="input"
                    value={form.purchase_uom}
                    onChange={handleChange}
                    placeholder="e.g. bag / box"
                  />
                </div>
                <div className="field">
                  <label htmlFor="prod-purchase-factor">
                    1 Purchase Unit = ? {form.base_uom || "Base"}
                  </label>
                  <input
                    id="prod-purchase-factor"
                    name="purchase_uom_factor"
                    type="number"
                    step="0.000001"
                    min="0.000001"
                    className="input num"
                    value={form.purchase_uom_factor}
                    onChange={handleChange}
                    placeholder="e.g. 50"
                  />
                </div>
              </div>

              <div className="form-grid-2">
                <div className="field">
                  <label htmlFor="prod-sales-uom">Sales Unit (Optional)</label>
                  <input
                    id="prod-sales-uom"
                    name="sales_uom"
                    className="input"
                    value={form.sales_uom}
                    onChange={handleChange}
                    placeholder="e.g. packet / kg"
                  />
                </div>
                <div className="field">
                  <label htmlFor="prod-sales-factor">
                    1 Sales Unit = ? {form.base_uom || "Base"}
                  </label>
                  <input
                    id="prod-sales-factor"
                    name="sales_uom_factor"
                    type="number"
                    step="0.000001"
                    min="0.000001"
                    className="input num"
                    value={form.sales_uom_factor}
                    onChange={handleChange}
                    placeholder="e.g. 1"
                  />
                </div>
              </div>
            </div>

            <div className="form-grid-2">
              <div className="field">
                <label htmlFor="prod-def-purchase-uom">Default Purchase Unit</label>
                <select
                  id="prod-def-purchase-uom"
                  name="default_purchase_uom"
                  className="select"
                  value={form.default_purchase_uom || form.purchase_uom || form.base_uom}
                  onChange={handleChange}
                >
                  {purchaseUnitOptions.map((u) => (
                    <option key={u} value={u}>
                      {u}
                    </option>
                  ))}
                </select>
              </div>

              <div className="field">
                <label htmlFor="prod-def-sales-uom">Default Sales Unit</label>
                <select
                  id="prod-def-sales-uom"
                  name="default_sales_uom"
                  className="select"
                  value={form.default_sales_uom || form.sales_uom || form.base_uom}
                  onChange={handleChange}
                >
                  {salesUnitOptions.map((u) => (
                    <option key={u} value={u}>
                      {u}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="form-grid-3">
              <div className="field">
                <label htmlFor="prod-barcode">Barcode (Optional)</label>
                <input
                  id="prod-barcode"
                  name="barcode"
                  className="input"
                  value={form.barcode}
                  onChange={handleChange}
                  placeholder="Optional item barcode"
                />
              </div>

              <div className="field">
                <label htmlFor="prod-gst">GST Rate (%) *</label>
                <input
                  id="prod-gst"
                  name="gst_rate"
                  type="number"
                  step="0.01"
                  min="0"
                  max="100"
                  className="input num"
                  value={form.gst_rate}
                  onChange={handleChange}
                />
              </div>

              <div className="field">
                <label htmlFor="prod-tax-mode">Tax Mode *</label>
                <select
                  id="prod-tax-mode"
                  name="is_tax_inclusive"
                  className="select"
                  value={form.is_tax_inclusive ? "inclusive" : "exclusive"}
                  onChange={handleChange}
                >
                  <option value="exclusive">Tax Exclusive (GST added extra)</option>
                  <option value="inclusive">Tax Inclusive (GST included in price)</option>
                </select>
              </div>
            </div>

            <div className="form-grid-3">
              <div className="field">
                <label htmlFor="prod-purchase">Purchase Price (₹) *</label>
                <input
                  id="prod-purchase"
                  name="default_purchase_price"
                  type="number"
                  step="0.01"
                  min="0"
                  className="input num"
                  value={form.default_purchase_price}
                  onChange={handleChange}
                />
              </div>

              <div className="field">
                <label htmlFor="prod-sale">Selling Price (₹) *</label>
                <input
                  id="prod-sale"
                  name="default_sale_price"
                  type="number"
                  step="0.01"
                  min="0"
                  className="input num"
                  value={form.default_sale_price}
                  onChange={handleChange}
                />
              </div>

              <div className="field">
                <label htmlFor="prod-mrp">MRP (₹)</label>
                <input
                  id="prod-mrp"
                  name="mrp"
                  type="number"
                  step="0.01"
                  min="0"
                  className="input num"
                  value={form.mrp}
                  onChange={handleChange}
                  placeholder="Optional"
                />
              </div>
            </div>

            {isEditing && (
              <div className="field">
                <label htmlFor="prod-price-reason">Price Change Reason (Optional)</label>
                <input
                  id="prod-price-reason"
                  name="price_change_reason"
                  className="input"
                  value={form.price_change_reason}
                  onChange={handleChange}
                  placeholder="Recorded in selling price history when selling price/MRP changes"
                />
              </div>
            )}

            <div className="form-grid-3">
              <div className="field">
                <label htmlFor="prod-min">Minimum Stock *</label>
                <input
                  id="prod-min"
                  name="min_stock_level"
                  type="number"
                  step="0.001"
                  min="0"
                  className="input num"
                  value={form.min_stock_level}
                  onChange={handleChange}
                />
              </div>

              <div className="field">
                <label htmlFor="prod-max">Maximum Stock</label>
                <input
                  id="prod-max"
                  name="max_stock_level"
                  type="number"
                  step="0.001"
                  min="0"
                  className="input num"
                  value={form.max_stock_level}
                  onChange={handleChange}
                  placeholder="Optional"
                />
              </div>

              <div className="field">
                <label htmlFor="prod-hsn">HSN / SAC Code</label>
                <input
                  id="prod-hsn"
                  name="hsn_sac_code"
                  className="input"
                  value={form.hsn_sac_code}
                  onChange={handleChange}
                  placeholder="e.g. 31021000"
                />
              </div>
            </div>

            {!isEditing && (
              <div
                style={{
                  fontSize: "0.79rem",
                  color: "var(--text-muted)",
                  background: "var(--bg-subtle)",
                  border: "1px solid var(--border-subtle)",
                  borderRadius: "var(--radius-sm)",
                  padding: "8px 11px",
                }}
              >
                Initial stock balance starts at 0 {form.base_uom || "units"}. Stock quantities and weighted-average valuation are updated through Goods Receipt Notes and stock movements.
              </div>
            )}

            <div className="checkbox-row">
              <label className="checkbox-label">
                <input
                  type="checkbox"
                  name="track_batch"
                  checked={form.track_batch}
                  onChange={handleChange}
                />
                Batch tracking
              </label>

              <label className="checkbox-label">
                <input
                  type="checkbox"
                  name="track_expiry"
                  checked={form.track_expiry}
                  onChange={handleChange}
                />
                Expiry tracking (requires batch tracking)
              </label>

              <label className="checkbox-label">
                <input
                  type="checkbox"
                  name="is_active"
                  checked={form.is_active}
                  onChange={handleChange}
                />
                Active product
              </label>
            </div>
          </div>

          <div className="modal-footer">
            <button type="button" className="btn btn-secondary" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting
                ? "Saving..."
                : isEditing
                  ? "Save Changes"
                  : "Create Product"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
