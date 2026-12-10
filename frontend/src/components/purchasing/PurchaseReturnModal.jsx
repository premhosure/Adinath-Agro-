import { useEffect, useState } from "react";
import { AlertCircle, Plus, Trash2, X } from "lucide-react";
import { apiRequest } from "../../api/client";
import { formatPrice } from "../../utils/formatters";

export default function PurchaseReturnModal({
  isOpen,
  onClose,
  onSaved,
  suppliers = [],
  products = [],
}) {
  const [supplierId, setSupplierId] = useState("");
  const [billId, setBillId] = useState("");
  const [bills, setBills] = useState([]);
  const [returnDate, setReturnDate] = useState(new Date().toISOString().slice(0, 10));
  const [reason, setReason] = useState("");
  const [notes, setNotes] = useState("");
  const [items, setItems] = useState([
    { product_id: "", bill_item_id: null, entered_uom: "NOS", return_qty: "1", unit_price: "0", gst_rate: "0" },
  ]);
  const [idemKey, setIdemKey] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!isOpen) return;
    setError("");
    setReturnDate(new Date().toISOString().slice(0, 10));
    setReason("");
    setNotes("");
    setBillId("");
    setSupplierId(suppliers[0]?.id || "");
    setItems([
      { product_id: "", bill_item_id: null, entered_uom: "NOS", return_qty: "1", unit_price: "0", gst_rate: "0" },
    ]);
    setIdemKey(
      typeof crypto !== "undefined" && crypto.randomUUID
        ? crypto.randomUUID()
        : `pret-${Date.now()}-${Math.random().toString(16).slice(2)}`
    );
  }, [isOpen, suppliers]);

  useEffect(() => {
    if (!isOpen || !supplierId) {
      setBills([]);
      return;
    }
    apiRequest("/api/purchasing/bills", {
      params: { supplier_id: supplierId, status: "POSTED", page: 1, page_size: 100 },
    })
      .then((res) => setBills(res?.items || []))
      .catch(() => setBills([]));
  }, [isOpen, supplierId]);

  if (!isOpen) return null;

  function handleSelectBill(selectedId) {
    setBillId(selectedId);
    const bill = bills.find((b) => b.id === selectedId);
    if (!bill) return;
    const prefilled = (bill.items || [])
      .filter((it) => it.product_id)
      .map((it) => ({
        product_id: it.product_id,
        bill_item_id: it.id,
        entered_uom: it.entered_uom || "NOS",
        return_qty: String(Number(it.quantity)),
        unit_price: String(Number(it.unit_price)),
        gst_rate: String(Number(it.gst_rate)),
      }));
    if (prefilled.length > 0) setItems(prefilled);
  }

  function updateItem(idx, patch) {
    setItems((prev) =>
      prev.map((row, i) => {
        if (i !== idx) return row;
        const next = { ...row, ...patch };
        if (patch.product_id !== undefined) {
          const prod = products.find((p) => p.id === patch.product_id);
          if (prod) {
            next.bill_item_id = null;
            next.entered_uom = prod.base_uom || "NOS";
            next.unit_price = String(Number(prod.default_purchase_price || 0));
            next.gst_rate = String(Number(prod.gst_rate || 0));
          }
        }
        return next;
      })
    );
  }

  const estimatedTotal = items.reduce((sum, r) => {
    const qty = Number(r.return_qty || 0);
    const rate = Number(r.unit_price || 0);
    const gst = Number(r.gst_rate || 0);
    const base = qty * rate;
    return sum + base + (base * gst) / 100;
  }, 0);

  async function handleSubmit(e) {
    e.preventDefault();
    setSubmitting(true);
    setError("");
    try {
      if (!supplierId) throw new Error("Select a supplier.");
      if (!reason.trim()) throw new Error("Enter a purchase return reason.");
      const cleaned = items
        .filter((r) => r.product_id && Number(r.return_qty) > 0)
        .map((r) => ({
          product_id: r.product_id,
          bill_item_id: r.bill_item_id || null,
          entered_uom: r.entered_uom || "NOS",
          return_qty: String(r.return_qty),
          unit_price: r.unit_price ? String(r.unit_price) : null,
          gst_rate: r.gst_rate !== "" ? String(r.gst_rate) : null,
        }));
      if (cleaned.length === 0) throw new Error("Select at least one product and return quantity.");

      const res = await apiRequest("/api/purchasing/returns", {
        method: "POST",
        headers: { "Idempotency-Key": idemKey },
        body: {
          supplier_id: supplierId,
          supplier_bill_id: billId || null,
          return_date: returnDate,
          reason: reason.trim(),
          notes: notes.trim() || null,
          post_immediately: true,
          idempotency_key: idemKey,
          items: cleaned,
        },
      });
      await onSaved(res);
      onClose();
    } catch (err) {
      setError(err.message || "Unable to post purchase return.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="modal-backdrop">
      <div className="modal-panel" style={{ maxWidth: 820 }}>
        <div className="modal-header">
          <h3>Create Purchase Return &amp; Debit Note</h3>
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
                <select
                  className="select"
                  value={supplierId}
                  onChange={(e) => {
                    setSupplierId(e.target.value);
                    setBillId("");
                  }}
                  required
                >
                  <option value="">Select Supplier</option>
                  {suppliers.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.supplier_code} — {s.name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label>Reference Supplier Bill (Optional)</label>
                <select className="select" value={billId} onChange={(e) => handleSelectBill(e.target.value)}>
                  <option value="">Direct Stock Return / Unlinked</option>
                  {bills.map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.bill_number} (Open: ₹{formatPrice(b.outstanding_amount)})
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label>Return Date</label>
                <input
                  type="date"
                  className="input"
                  value={returnDate}
                  onChange={(e) => setReturnDate(e.target.value)}
                  required
                />
              </div>
            </div>

            <div className="field" style={{ marginBottom: 12 }}>
              <label>Return Reason</label>
              <input
                className="input"
                placeholder="e.g., Damaged packaging / Quality rejection / Excess delivery"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                required
              />
            </div>

            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
              <strong style={{ fontSize: "0.86rem" }}>Returned Items (Deducts Stock &amp; Reverses Input GST)</strong>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() =>
                  setItems((prev) => [
                    ...prev,
                    { product_id: "", bill_item_id: null, entered_uom: "NOS", return_qty: "1", unit_price: "0", gst_rate: "0" },
                  ])
                }
              >
                <Plus size={13} /> Add Product
              </button>
            </div>

            <table className="erp-table" style={{ marginBottom: 12 }}>
              <thead>
                <tr>
                  <th>Product</th>
                  <th style={{ width: 72 }}>UOM</th>
                  <th style={{ width: 90 }}>Return Qty</th>
                  <th style={{ width: 105 }}>Rate (₹)</th>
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
                        <option value="">Select Product</option>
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
                        value={row.return_qty}
                        onChange={(e) => updateItem(idx, { return_qty: e.target.value })}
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

            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <input
                className="input"
                style={{ width: "65%" }}
                placeholder="Optional internal notes"
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
              />
              <div style={{ fontSize: "0.94rem", fontWeight: 700, color: "var(--navy)" }}>
                Est. Debit Note: ₹{formatPrice(estimatedTotal)}
              </div>
            </div>
          </div>

          <div className="modal-footer">
            <button type="button" className="btn btn-secondary" onClick={onClose} disabled={submitting}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? "Posting..." : "Post Return & Issue Debit Note"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

