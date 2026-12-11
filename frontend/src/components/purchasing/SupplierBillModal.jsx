import { useEffect, useRef, useState } from "react";
import { AlertCircle, Plus, Trash2, X } from "lucide-react";
import { apiRequest } from "../../api/client";
import { formatPrice, formatQuantity } from "../../utils/formatters";

export default function SupplierBillModal({
  isOpen,
  onClose,
  onSaved,
  grn = null,
  suppliers = [],
  products = [],
}) {
  const [supplierId, setSupplierId] = useState("");
  const [supplierInvNo, setSupplierInvNo] = useState("");
  const [billDate, setBillDate] = useState(new Date().toISOString().slice(0, 10));
  const [dueDate, setDueDate] = useState("");
  const [isItcEligible, setIsItcEligible] = useState(true);
  const [postImmediately, setPostImmediately] = useState(true);
  const [notes, setNotes] = useState("");
  const [items, setItems] = useState([
    { product_id: "", description: "", entered_uom: "NOS", quantity: "1", unit_price: "0", gst_rate: "0" },
  ]);
  const [idemKey, setIdemKey] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const wasOpenRef = useRef(false);
  const submitLockRef = useRef(false);

  useEffect(() => {
    const justOpened = isOpen && !wasOpenRef.current;
    wasOpenRef.current = isOpen;
    if (!justOpened) return;

    setError("");
    const today = new Date().toISOString().slice(0, 10);
    setBillDate(today);
    setDueDate("");
    setIsItcEligible(true);
    setPostImmediately(true);
    setIdemKey(
      typeof crypto !== "undefined" && crypto.randomUUID
        ? crypto.randomUUID()
        : `bill-${Date.now()}-${Math.random().toString(16).slice(2)}`
    );

    if (grn) {
      setSupplierId(grn.supplier_id);
      setSupplierInvNo(grn.supplier_invoice_no || "");
      setNotes(`Supplier bill against ${grn.grn_number}`);
      setItems([]);
    } else {
      setSupplierId(suppliers[0]?.id || "");
      setSupplierInvNo("");
      setNotes("");
      setItems([
        { product_id: "", description: "", entered_uom: "NOS", quantity: "1", unit_price: "0", gst_rate: "0" },
      ]);
    }
  }, [grn, isOpen, suppliers]);

  if (!isOpen) return null;

  function updateItem(idx, patch) {
    setItems((prev) =>
      prev.map((row, i) => {
        if (i !== idx) return row;
        const next = { ...row, ...patch };
        if (patch.product_id !== undefined) {
          const prod = products.find((p) => p.id === patch.product_id);
          if (prod) {
            next.description = prod.name;
            next.entered_uom = prod.base_uom || "NOS";
            next.unit_price = String(Number(prod.default_purchase_price || 0));
            next.gst_rate = String(Number(prod.gst_rate || 0));
          }
        }
        return next;
      })
    );
  }

  async function handleSubmit(e) {
    e.preventDefault();
    if (submitLockRef.current) return;
    submitLockRef.current = true;
    setSubmitting(true);
    setError("");
    try {
      if (dueDate && billDate && dueDate < billDate) {
        throw new Error("Due date cannot be before bill date.");
      }
      if (grn) {
        const res = await apiRequest(`/api/purchasing/grns/${grn.id}/bill`, {
          method: "POST",
          headers: { "Idempotency-Key": idemKey },
          body: {
            supplier_invoice_number: supplierInvNo.trim() || null,
            bill_date: billDate,
            due_date: dueDate || null,
            is_itc_eligible: isItcEligible,
            post_immediately: postImmediately,
            notes: notes.trim() || null,
            idempotency_key: idemKey,
          },
        });
        await onSaved(res);
      } else {
        if (!supplierId) {
          throw new Error("Please select a supplier.");
        }
        const cleanedItems = items
          .filter((r) => Number(r.quantity) > 0 && (r.product_id || r.description.trim()))
          .map((r) => ({
            product_id: r.product_id || null,
            description: r.description.trim() || undefined,
            entered_uom: r.entered_uom || "NOS",
            quantity: r.quantity,
            unit_price: r.unit_price || "0",
            gst_rate: r.gst_rate || "0",
            is_itc_eligible: isItcEligible,
          }));
        if (cleanedItems.length === 0) {
          throw new Error("Add at least one valid bill line item.");
        }
        const res = await apiRequest("/api/purchasing/bills", {
          method: "POST",
          headers: { "Idempotency-Key": idemKey },
          body: {
            supplier_id: supplierId,
            supplier_invoice_number: supplierInvNo.trim() || null,
            bill_date: billDate,
            due_date: dueDate || null,
            is_itc_eligible: isItcEligible,
            post_immediately: postImmediately,
            notes: notes.trim() || null,
            idempotency_key: idemKey,
            items: cleanedItems,
          },
        });
        await onSaved(res);
      }
      onClose();
    } catch (err) {
      setError(err.message || "Unable to save supplier bill.");
    } finally {
      submitLockRef.current = false;
      setSubmitting(false);
    }
  }

  return (
    <div className="modal-backdrop">
      <div className="modal-panel" style={{ maxWidth: 820 }}>
        <div className="modal-header">
          <h3>{grn ? `Convert ${grn.grn_number} to Supplier Bill` : "Create Supplier Bill (AP)"}</h3>
          <button type="button" className="icon-btn" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <form onSubmit={handleSubmit}>
          <div className="modal-body">
            {error && (
              <div className="alert alert-error" style={{ marginBottom: 12 }}>
                <AlertCircle size={15} />
                <span>{error}</span>
              </div>
            )}

            <div className="form-grid-3" style={{ marginBottom: 12 }}>
              <div className="field">
                <label>Supplier</label>
                {grn ? (
                  <input className="input" disabled value={grn.supplier_name} />
                ) : (
                  <select className="select" value={supplierId} onChange={(e) => setSupplierId(e.target.value)} required>
                    <option value="">Select Supplier</option>
                    {suppliers.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.supplier_code} — {s.name}
                      </option>
                    ))}
                  </select>
                )}
              </div>
              <div className="field">
                <label>Supplier Invoice No.</label>
                <input
                  className="input"
                  placeholder="Vendor Tax Invoice #"
                  value={supplierInvNo}
                  onChange={(e) => setSupplierInvNo(e.target.value)}
                />
              </div>
              <div className="field">
                <label>Bill Date</label>
                <input type="date" className="input" value={billDate} onChange={(e) => setBillDate(e.target.value)} required />
              </div>
            </div>

            <div className="form-grid-3" style={{ marginBottom: 12 }}>
              <div className="field">
                <label>Due Date (Optional)</label>
                <input type="date" className="input" value={dueDate} onChange={(e) => setDueDate(e.target.value)} />
              </div>
              <div className="field" style={{ display: "flex", alignItems: "flex-end", paddingBottom: 8 }}>
                <label style={{ display: "flex", alignItems: "center", gap: 6, margin: 0, cursor: "pointer" }}>
                  <input type="checkbox" checked={isItcEligible} onChange={(e) => setIsItcEligible(e.target.checked)} />
                  GST Input Tax Credit (ITC) Eligible
                </label>
              </div>
              <div className="field" style={{ display: "flex", alignItems: "flex-end", paddingBottom: 8 }}>
                <label style={{ display: "flex", alignItems: "center", gap: 6, margin: 0, cursor: "pointer" }}>
                  <input type="checkbox" checked={postImmediately} onChange={(e) => setPostImmediately(e.target.checked)} />
                  Post immediately to AP &amp; GL
                </label>
              </div>
            </div>

            {grn ? (
              <div style={{ marginBottom: 12 }}>
                <div style={{ fontSize: "0.8rem", color: "var(--text-muted)", marginBottom: 6 }}>
                  Billing clears 2150 GRNI (₹{formatPrice(grn.total_received_value)}) into 2100 Accounts Payable without changing physical stock.
                </div>
                <table className="erp-table">
                  <thead>
                    <tr>
                      <th>Product</th>
                      <th className="text-right">Received Qty</th>
                      <th className="text-right">Unit Cost</th>
                      <th className="text-right">GRNI Value (₹)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(grn.items || []).map((it) => (
                      <tr key={it.id}>
                        <td>{it.product_sku || ""} {it.product_sku ? "—" : ""} {it.product_name}</td>
                        <td className="text-right num">{formatQuantity(it.received_qty)} {it.entered_uom}</td>
                        <td className="text-right num">{formatPrice(it.unit_cost_per_base)}</td>
                        <td className="text-right num">{formatPrice(it.line_value)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div style={{ marginBottom: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                  <strong style={{ fontSize: "0.86rem" }}>Bill Line Items</strong>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() =>
                      setItems((prev) => [
                        ...prev,
                        { product_id: "", description: "", entered_uom: "NOS", quantity: "1", unit_price: "0", gst_rate: "0" },
                      ])
                    }
                  >
                    <Plus size={13} /> Add Line
                  </button>
                </div>
                <table className="erp-table">
                  <thead>
                    <tr>
                      <th>Product (Optional)</th>
                      <th>Description</th>
                      <th style={{ width: 72 }}>UOM</th>
                      <th style={{ width: 82 }}>Qty</th>
                      <th style={{ width: 100 }}>Rate (₹)</th>
                      <th style={{ width: 76 }}>GST %</th>
                      <th style={{ width: 38 }} />
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((row, idx) => (
                      <tr key={idx}>
                        <td>
                          <select
                            className="select"
                            value={row.product_id}
                            onChange={(e) => updateItem(idx, { product_id: e.target.value })}
                          >
                            <option value="">Service / Direct Expense</option>
                            {products.map((p) => (
                              <option key={p.id} value={p.id}>
                                {p.sku} — {p.name}
                              </option>
                            ))}
                          </select>
                        </td>
                        <td>
                          <input
                            className="input"
                            placeholder="Description"
                            value={row.description}
                            onChange={(e) => updateItem(idx, { description: e.target.value })}
                          />
                        </td>
                        <td>
                          <input
                            className="input"
                            value={row.entered_uom}
                            onChange={(e) => updateItem(idx, { entered_uom: e.target.value })}
                          />
                        </td>
                        <td>
                          <input
                            type="number"
                            step="0.001"
                            min="0.001"
                            className="input text-right"
                            value={row.quantity}
                            onChange={(e) => updateItem(idx, { quantity: e.target.value })}
                          />
                        </td>
                        <td>
                          <input
                            type="number"
                            step="0.01"
                            min="0"
                            className="input text-right"
                            value={row.unit_price}
                            onChange={(e) => updateItem(idx, { unit_price: e.target.value })}
                          />
                        </td>
                        <td>
                          <input
                            type="number"
                            step="0.01"
                            min="0"
                            className="input text-right"
                            value={row.gst_rate}
                            onChange={(e) => updateItem(idx, { gst_rate: e.target.value })}
                          />
                        </td>
                        <td>
                          {items.length > 1 && (
                            <button
                              type="button"
                              className="icon-btn icon-btn-danger"
                              onClick={() => setItems((prev) => prev.filter((_, i) => i !== idx))}
                            >
                              <Trash2 size={13} />
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <div className="field">
              <label>Notes</label>
              <input className="input" value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Optional bill memo" />
            </div>
          </div>

          <div className="modal-footer">
            <button type="button" className="btn btn-secondary" onClick={onClose} disabled={submitting}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? "Saving..." : postImmediately ? "Post Supplier Bill" : "Save Draft Bill"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
