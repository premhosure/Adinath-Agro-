import { useEffect, useState } from "react";
import { AlertCircle, X } from "lucide-react";
import { formatPrice, formatQuantity } from "../../utils/formatters";

export default function GrnModal({
  isOpen,
  onClose,
  onSubmitGrn,
  purchaseOrder,
}) {
  const [receiptDate, setReceiptDate] = useState(new Date().toISOString().slice(0, 10));
  const [supplierInvoiceNo, setSupplierInvoiceNo] = useState("");
  const [notes, setNotes] = useState("");
  const [lines, setLines] = useState([]);
  const [idemKey, setIdemKey] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!isOpen || !purchaseOrder) return;
    setError("");
    setReceiptDate(new Date().toISOString().slice(0, 10));
    setSupplierInvoiceNo("");
    setNotes("");
    setIdemKey(
      typeof crypto !== "undefined" && crypto.randomUUID
        ? crypto.randomUUID()
        : `grn-${Date.now()}-${Math.random().toString(16).slice(2)}`
    );
    setLines(
      (purchaseOrder.items || [])
        .filter((item) => Number(item.pending_base_qty) > 0)
        .map((item) => {
          const factor = Number(item.uom_factor || 1);
          const pendingEntered = factor > 0 ? Number(item.pending_base_qty) / factor : 0;
          return {
            po_item_id: item.id,
            product_name: item.product_name,
            product_sku: item.product_sku,
            base_uom: item.base_uom,
            entered_uom: item.entered_uom,
            uom_factor: item.uom_factor,
            pending_base_qty: item.pending_base_qty,
            base_unit_cost: item.base_unit_cost,
            track_batch: item.track_batch,
            track_expiry: item.track_expiry,
            received_qty: String(Number(pendingEntered.toFixed(3))),
            batch_number: "",
            manufacture_date: "",
            expiry_date: "",
          };
        })
    );
  }, [isOpen, purchaseOrder]);

  if (!isOpen || !purchaseOrder) return null;

  function updateLine(idx, patch) {
    setLines((prev) => prev.map((line, i) => (i === idx ? { ...line, ...patch } : line)));
  }

  async function handleSubmit(e) {
    e.preventDefault();
    const activeLines = lines.filter((l) => Number(l.received_qty || 0) > 0);
    if (activeLines.length === 0) {
      setError("Enter a positive quantity on at least one pending item.");
      return;
    }

    for (const l of activeLines) {
      const baseClaim = Number(l.received_qty) * Number(l.uom_factor || 1);
      if (baseClaim > Number(l.pending_base_qty) + 0.0001) {
        setError(
          `Received quantity for ${l.product_name} exceeds pending ${formatQuantity(l.pending_base_qty)} ${l.base_uom}.`
        );
        return;
      }
      if (l.track_batch && !l.batch_number.trim()) {
        setError(`Batch number is required for ${l.product_name}.`);
        return;
      }
      if (l.track_expiry && !l.expiry_date) {
        setError(`Expiry date is required for ${l.product_name}.`);
        return;
      }
    }

    setError("");
    setSubmitting(true);
    try {
      await onSubmitGrn(
        {
          purchase_order_id: purchaseOrder.id,
          receipt_date: receiptDate,
          supplier_invoice_no: supplierInvoiceNo.trim() || null,
          notes: notes.trim() || null,
          idempotency_key: idemKey,
          items: activeLines.map((l) => ({
            po_item_id: l.po_item_id,
            entered_uom: l.entered_uom,
            received_qty: l.received_qty,
            batch_number: l.batch_number.trim() || null,
            manufacture_date: l.manufacture_date || null,
            expiry_date: l.expiry_date || null,
          })),
        },
        idemKey
      );
      onClose();
    } catch (err) {
      setError(err.message || "Unable to post Goods Receipt Note.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 940 }}>
        <div className="modal-header">
          <h3>Receive Goods (GRN) — {purchaseOrder.po_number}</h3>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={onClose}
            aria-label="Close GRN modal"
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
                <label htmlFor="grn-date">Receipt Date *</label>
                <input
                  id="grn-date"
                  type="date"
                  className="input"
                  value={receiptDate}
                  onChange={(e) => setReceiptDate(e.target.value)}
                  required
                />
              </div>

              <div className="field">
                <label htmlFor="grn-inv">Supplier Delivery / Ref No.</label>
                <input
                  id="grn-inv"
                  className="input"
                  value={supplierInvoiceNo}
                  onChange={(e) => setSupplierInvoiceNo(e.target.value)}
                  placeholder="e.g. DC-2026-081"
                />
              </div>

              <div className="field">
                <label htmlFor="grn-notes">Notes</label>
                <input
                  id="grn-notes"
                  className="input"
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  placeholder="Inspection notes"
                />
              </div>
            </div>

            <div className="table-wrap">
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>Product</th>
                    <th className="text-right">Pending (Base)</th>
                    <th>Receive Qty ({lines[0]?.entered_uom || "Unit"})</th>
                    <th className="text-right">Base Cost/Unit</th>
                    <th>Batch No.</th>
                    <th>Expiry Date</th>
                  </tr>
                </thead>
                <tbody>
                  {lines.map((l, idx) => (
                    <tr key={l.po_item_id}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{l.product_name}</div>
                        <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                          {l.product_sku} • Unit: {l.entered_uom} (×{formatQuantity(l.uom_factor)} {l.base_uom})
                        </div>
                      </td>
                      <td className="text-right num">
                        {formatQuantity(l.pending_base_qty)} {l.base_uom}
                      </td>
                      <td style={{ width: 110 }}>
                        <input
                          type="number"
                          step="0.001"
                          min="0"
                          className="input num"
                          value={l.received_qty}
                          onChange={(e) => updateLine(idx, { received_qty: e.target.value })}
                        />
                      </td>
                      <td className="text-right num">₹{formatPrice(l.base_unit_cost)}</td>
                      <td style={{ width: 140 }}>
                        <input
                          className="input"
                          value={l.batch_number}
                          onChange={(e) => updateLine(idx, { batch_number: e.target.value })}
                          placeholder={l.track_batch ? "Required *" : "Optional"}
                          required={l.track_batch}
                        />
                      </td>
                      <td style={{ width: 150 }}>
                        <input
                          type="date"
                          className="input"
                          value={l.expiry_date}
                          onChange={(e) => updateLine(idx, { expiry_date: e.target.value })}
                          required={l.track_expiry}
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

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
              Posting this GRN atomically increases inventory stock, recalculates Weighted Average Cost (WAC), updates physical batch balances, records an immutable Stock Movement, and posts a balanced Inventory / GRNI journal entry.
            </div>
          </div>

          <div className="modal-footer">
            <button type="button" className="btn btn-secondary" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? "Posting GRN..." : "Post Goods Receipt"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
