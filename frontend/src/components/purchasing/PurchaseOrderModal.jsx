import { useEffect, useState } from "react";
import { AlertCircle, Plus, Trash2, X } from "lucide-react";
import { formatPrice } from "../../utils/formatters";

function createLine(products, defaultProduct = null) {
  const prod = defaultProduct || products[0] || null;
  return {
    product_id: prod?.id || "",
    entered_uom: prod ? prod.default_purchase_uom || prod.base_uom : "",
    ordered_qty: "1",
    unit_price: prod ? String(prod.default_purchase_price ?? "0.00") : "0.00",
    discount_amount: "0.00",
    gst_rate: prod ? String(prod.gst_rate ?? "0.00") : "0.00",
    is_tax_inclusive: prod ? Boolean(prod.is_tax_inclusive) : false,
  };
}

function getUomOptions(product) {
  if (!product) return [];
  return Array.from(
    new Set(
      [
        product.base_uom,
        product.purchase_uom,
        ...(product.uom_conversions || []).map((c) => c.uom_name),
      ].filter(Boolean)
    )
  );
}

function computeLinePreview(line) {
  const qty = Number(line.ordered_qty || 0);
  const rate = Number(line.unit_price || 0);
  const discount = Number(line.discount_amount || 0);
  const gst = Number(line.gst_rate || 0);
  const gross = Math.max(0, qty * rate - discount);
  if (line.is_tax_inclusive && gst > 0) {
    const taxable = gross / (1 + gst / 100);
    return { taxable, tax: gross - taxable, total: gross };
  }
  const tax = (gross * gst) / 100;
  return { taxable: gross, tax, total: gross + tax };
}

export default function PurchaseOrderModal({
  isOpen,
  onClose,
  onSave,
  suppliers,
  products,
  po = null,
  prefill = null,
}) {
  const isEditing = Boolean(po);
  const activeSuppliers = suppliers.filter((s) => s.is_active);
  const activeProducts = products.filter((p) => p.is_active && p.item_type === "goods");

  const [supplierId, setSupplierId] = useState("");
  const [poDate, setPoDate] = useState(new Date().toISOString().slice(0, 10));
  const [expectedDate, setExpectedDate] = useState("");
  const [paymentTerms, setPaymentTerms] = useState("");
  const [notes, setNotes] = useState("");
  const [lines, setLines] = useState([]);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!isOpen) return;
    setError("");
    if (po) {
      setSupplierId(po.supplier_id);
      setPoDate(po.po_date);
      setExpectedDate(po.expected_delivery_date || "");
      setPaymentTerms(po.payment_terms || "");
      setNotes(po.notes || "");
      setLines(
        po.items.map((item) => ({
          product_id: item.product_id,
          entered_uom: item.entered_uom,
          ordered_qty: String(item.ordered_qty),
          unit_price: String(item.unit_price),
          discount_amount: String(item.discount_amount),
          gst_rate: String(item.gst_rate),
          is_tax_inclusive: Boolean(item.is_tax_inclusive),
        }))
      );
    } else if (prefill && prefill.productId) {
      const targetProd = activeProducts.find((p) => p.id === prefill.productId) || activeProducts[0] || null;
      const targetSup =
        (prefill.supplierId && activeSuppliers.find((s) => s.id === prefill.supplierId)) ||
        activeSuppliers[0] ||
        null;
      setSupplierId(targetSup?.id || "");
      setPoDate(new Date().toISOString().slice(0, 10));
      setExpectedDate("");
      setPaymentTerms(targetSup?.payment_terms || "");
      setNotes("Created from Low Stock replenishment shortcut");
      if (targetProd) {
        const line = createLine(activeProducts, targetProd);
        if (prefill.suggestedQty && Number(prefill.suggestedQty) > 0) {
          line.ordered_qty = String(prefill.suggestedQty);
        }
        setLines([line]);
      } else {
        setLines([]);
      }
    } else {
      const defSup = activeSuppliers[0];
      setSupplierId(defSup?.id || "");
      setPoDate(new Date().toISOString().slice(0, 10));
      setExpectedDate("");
      setPaymentTerms(defSup?.payment_terms || "");
      setNotes("");
      setLines(activeProducts.length > 0 ? [createLine(activeProducts)] : []);
    }
  }, [isOpen, po, prefill]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!isOpen) return null;

  function updateLine(idx, patch) {
    setLines((prev) => prev.map((line, i) => (i === idx ? { ...line, ...patch } : line)));
  }

  function handleProductChange(idx, productId) {
    const prod = activeProducts.find((p) => p.id === productId);
    if (!prod) {
      updateLine(idx, { product_id: productId });
      return;
    }
    updateLine(idx, {
      product_id: productId,
      entered_uom: prod.default_purchase_uom || prod.base_uom,
      unit_price: String(prod.default_purchase_price ?? "0.00"),
      gst_rate: String(prod.gst_rate ?? "0.00"),
      is_tax_inclusive: Boolean(prod.is_tax_inclusive),
    });
  }

  async function handleSubmit(e) {
    e.preventDefault();
    if (!supplierId) {
      setError("Select a supplier.");
      return;
    }
    if (lines.length === 0) {
      setError("Add at least one product line.");
      return;
    }
    for (const line of lines) {
      if (!line.product_id || Number(line.ordered_qty) <= 0 || Number(line.unit_price) < 0) {
        setError("Each line must have a valid product, positive quantity, and non-negative rate.");
        return;
      }
    }

    setError("");
    setSubmitting(true);
    const itemsPayload = lines.map((l) => ({
      product_id: l.product_id,
      entered_uom: l.entered_uom || null,
      ordered_qty: l.ordered_qty,
      unit_price: l.unit_price,
      discount_amount: l.discount_amount || "0.00",
      gst_rate: l.gst_rate === "" ? "0.00" : l.gst_rate,
      is_tax_inclusive: Boolean(l.is_tax_inclusive),
    }));

    const payload = isEditing
      ? {
          expected_delivery_date: expectedDate || null,
          payment_terms: paymentTerms.trim() || null,
          notes: notes.trim() || null,
          items: itemsPayload,
        }
      : {
          supplier_id: supplierId,
          po_date: poDate,
          expected_delivery_date: expectedDate || null,
          payment_terms: paymentTerms.trim() || null,
          notes: notes.trim() || null,
          items: itemsPayload,
        };

    try {
      await onSave(payload);
      onClose();
    } catch (err) {
      setError(err.message || "Unable to save purchase order.");
    } finally {
      setSubmitting(false);
    }
  }

  const totals = lines.reduce(
    (acc, line) => {
      const p = computeLinePreview(line);
      return {
        taxable: acc.taxable + p.taxable,
        tax: acc.tax + p.tax,
        total: acc.total + p.total,
      };
    },
    { taxable: 0, tax: 0, total: 0 }
  );

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 920 }}>
        <div className="modal-header">
          <h3>{isEditing ? `Edit Purchase Order — ${po.po_number}` : "New Purchase Order"}</h3>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={onClose}
            aria-label="Close purchase order modal"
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

            <div className="form-grid-3">
              <div className="field">
                <label htmlFor="po-supplier">Supplier *</label>
                <select
                  id="po-supplier"
                  className="select"
                  disabled={isEditing}
                  value={supplierId}
                  onChange={(e) => {
                    const nextId = e.target.value;
                    setSupplierId(nextId);
                    const sup = activeSuppliers.find((s) => s.id === nextId);
                    if (sup?.payment_terms) setPaymentTerms(sup.payment_terms);
                  }}
                >
                  <option value="">Select supplier...</option>
                  {activeSuppliers.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name} ({s.supplier_code})
                    </option>
                  ))}
                </select>
              </div>

              <div className="field">
                <label htmlFor="po-date">PO Date *</label>
                <input
                  id="po-date"
                  type="date"
                  className="input"
                  disabled={isEditing}
                  value={poDate}
                  onChange={(e) => setPoDate(e.target.value)}
                />
              </div>

              <div className="field">
                <label htmlFor="po-expected">Expected Delivery</label>
                <input
                  id="po-expected"
                  type="date"
                  className="input"
                  value={expectedDate}
                  onChange={(e) => setExpectedDate(e.target.value)}
                />
              </div>
            </div>

            <div className="form-grid-2">
              <div className="field">
                <label htmlFor="po-terms">Payment Terms</label>
                <input
                  id="po-terms"
                  className="input"
                  value={paymentTerms}
                  onChange={(e) => setPaymentTerms(e.target.value)}
                  placeholder="e.g. Credit (30 Days)"
                />
              </div>

              <div className="field">
                <label htmlFor="po-notes">Notes</label>
                <input
                  id="po-notes"
                  className="input"
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  placeholder="Delivery or quality instructions"
                />
              </div>
            </div>

            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
              <strong style={{ fontSize: "0.9rem" }}>Order Line Items</strong>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setLines((prev) => [...prev, createLine(activeProducts)])}
                disabled={activeProducts.length === 0}
              >
                <Plus size={14} /> Add Line
              </button>
            </div>

            <div className="table-wrap">
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>Product</th>
                    <th>Unit</th>
                    <th>Qty</th>
                    <th>Rate (₹)</th>
                    <th>Discount (₹)</th>
                    <th>GST (%)</th>
                    <th className="text-right">Line Total (₹)</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {lines.map((line, idx) => {
                    const prod = activeProducts.find((p) => p.id === line.product_id);
                    const uomOpts = getUomOptions(prod);
                    const prev = computeLinePreview(line);
                    return (
                      <tr key={idx}>
                        <td style={{ minWidth: 190 }}>
                          <select
                            className="select"
                            value={line.product_id}
                            onChange={(e) => handleProductChange(idx, e.target.value)}
                          >
                            <option value="">Select product...</option>
                            {activeProducts.map((p) => (
                              <option key={p.id} value={p.id}>
                                {p.name} ({p.sku})
                              </option>
                            ))}
                          </select>
                        </td>
                        <td style={{ minWidth: 95 }}>
                          <select
                            className="select"
                            value={line.entered_uom}
                            onChange={(e) => updateLine(idx, { entered_uom: e.target.value })}
                          >
                            {uomOpts.map((u) => (
                              <option key={u} value={u}>
                                {u}
                              </option>
                            ))}
                          </select>
                        </td>
                        <td style={{ width: 85 }}>
                          <input
                            type="number"
                            step="0.001"
                            min="0.001"
                            className="input num"
                            value={line.ordered_qty}
                            onChange={(e) => updateLine(idx, { ordered_qty: e.target.value })}
                          />
                        </td>
                        <td style={{ width: 100 }}>
                          <input
                            type="number"
                            step="0.01"
                            min="0"
                            className="input num"
                            value={line.unit_price}
                            onChange={(e) => updateLine(idx, { unit_price: e.target.value })}
                          />
                        </td>
                        <td style={{ width: 95 }}>
                          <input
                            type="number"
                            step="0.01"
                            min="0"
                            className="input num"
                            value={line.discount_amount}
                            onChange={(e) => updateLine(idx, { discount_amount: e.target.value })}
                          />
                        </td>
                        <td style={{ width: 85 }}>
                          <input
                            type="number"
                            step="0.01"
                            min="0"
                            max="100"
                            className="input num"
                            value={line.gst_rate}
                            onChange={(e) => updateLine(idx, { gst_rate: e.target.value })}
                          />
                        </td>
                        <td className="text-right num" style={{ fontWeight: 600 }}>
                          {formatPrice(prev.total)}
                        </td>
                        <td>
                          <button
                            type="button"
                            className="icon-btn icon-btn-danger"
                            disabled={lines.length <= 1}
                            onClick={() =>
                              setLines((prevLines) => prevLines.filter((_, i) => i !== idx))
                            }
                            aria-label="Remove line"
                          >
                            <Trash2 size={14} />
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div
              style={{
                display: "flex",
                justifyContent: "flex-end",
                gap: 20,
                padding: "10px 14px",
                background: "var(--bg-subtle)",
                border: "1px solid var(--border-subtle)",
                borderRadius: "var(--radius-sm)",
                fontSize: "0.86rem",
              }}
            >
              <span>Taxable: <strong className="num">₹{formatPrice(totals.taxable)}</strong></span>
              <span>GST: <strong className="num">₹{formatPrice(totals.tax)}</strong></span>
              <span>
                Grand Total: <strong className="num" style={{ color: "var(--brand-primary)" }}>₹{formatPrice(totals.total)}</strong>
              </span>
            </div>
          </div>

          <div className="modal-footer">
            <button type="button" className="btn btn-secondary" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? "Saving..." : isEditing ? "Update Draft PO" : "Save Draft PO"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
