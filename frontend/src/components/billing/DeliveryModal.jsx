import { useEffect, useState } from "react";
import { AlertCircle, PackageCheck, X } from "lucide-react";
import { apiRequest } from "../../api/client";
import { formatQuantity } from "../../utils/formatters";

export default function DeliveryModal({ invoice, onClose, onSaved }) {
  const [deliveryDate, setDeliveryDate] = useState(new Date().toISOString().slice(0, 10));
  const [notes, setNotes] = useState("");
  const [lineQtys, setLineQtys] = useState({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!invoice?.items) return;
    const init = {};
    for (const item of invoice.items) {
      const pendingBase = Number(item.pending_base_quantity || 0);
      const factor = Number(item.uom_factor || 1);
      const defaultEntered = factor > 0 ? Math.floor((pendingBase / factor) * 1000) / 1000 : 0;
      init[item.id] = pendingBase > 0 ? String(defaultEntered) : "0";
    }
    setLineQtys(init);
    setError("");
  }, [invoice]);

  async function handleSubmit(e) {
    e.preventDefault();
    setError("");

    const payloadItems = [];
    for (const item of invoice.items || []) {
      const q = Number(lineQtys[item.id] || 0);
      if (q > 0) {
        payloadItems.push({
          invoice_item_id: item.id,
          entered_uom: item.entered_uom,
          delivered_qty: String(q),
        });
      }
    }

    if (!payloadItems.length) {
      setError("Enter a positive delivery quantity for at least one line.");
      return;
    }

    setSaving(true);
    try {
      const idemKey =
        typeof crypto !== "undefined" && crypto.randomUUID
          ? `del-${crypto.randomUUID()}`
          : `del-${Date.now()}`;
      const res = await apiRequest("/api/billing/deliveries", {
        method: "POST",
        headers: { "Idempotency-Key": idemKey },
        body: {
          invoice_id: invoice.id,
          delivery_date: deliveryDate,
          notes: notes.trim() || null,
          idempotency_key: idemKey,
          items: payloadItems,
        },
      });
      onSaved(res);
    } catch (err) {
      setError(err.message || "Delivery posting failed.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 780 }}>
        <div className="modal-header">
          <h3>
            Create Stock Delivery — {invoice?.invoice_number} ({invoice?.customer_name_snapshot})
          </h3>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <form onSubmit={handleSubmit}>
          <div className="modal-body">
            {error && (
              <div className="alert alert-error">
                <AlertCircle size={16} />
                <span>{error}</span>
              </div>
            )}

            <div className="alert" style={{ background: "#eef4fb", color: "var(--navy)" }}>
              <span>
                FEFO batch selection is enforced automatically. Expired batches and negative stock
                are rejected, and COGS is recognized progressively on actual delivered quantity.
              </span>
            </div>

            <div className="form-grid-2">
              <div className="field">
                <label>Delivery Date *</label>
                <input
                  type="date"
                  className="input"
                  value={deliveryDate}
                  onChange={(e) => setDeliveryDate(e.target.value)}
                  required
                />
              </div>
              <div className="field">
                <label>Delivery Notes</label>
                <input
                  className="input"
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  placeholder="Vehicle / challan / dispatch note"
                />
              </div>
            </div>

            <div className="table-wrap">
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>Product</th>
                    <th>Unit</th>
                    <th className="text-right">Invoiced (Base)</th>
                    <th className="text-right">Delivered (Base)</th>
                    <th className="text-right">Pending (Base)</th>
                    <th className="text-right">Deliver Now ({`Invoiced Unit`})</th>
                  </tr>
                </thead>
                <tbody>
                  {(invoice?.items || []).map((item) => {
                    const pendingBase = Number(item.pending_base_quantity || 0);
                    return (
                      <tr key={item.id}>
                        <td>
                          <div style={{ fontWeight: 500 }}>{item.product_name_snapshot}</div>
                          <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                            {item.product_sku_snapshot}
                          </div>
                        </td>
                        <td>
                          {item.entered_uom} ({formatQuantity(item.uom_factor)} {item.base_uom_snapshot})
                        </td>
                        <td className="text-right num">
                          {formatQuantity(item.base_quantity)} {item.base_uom_snapshot}
                        </td>
                        <td className="text-right num">
                          {formatQuantity(item.delivered_base_quantity)} {item.base_uom_snapshot}
                        </td>
                        <td className="text-right num" style={{ fontWeight: 600 }}>
                          {formatQuantity(pendingBase)} {item.base_uom_snapshot}
                        </td>
                        <td className="text-right" style={{ width: 150 }}>
                          <input
                            type="number"
                            step="0.001"
                            min="0"
                            className="input num"
                            style={{ padding: "5px 8px", textAlign: "right" }}
                            disabled={pendingBase <= 0}
                            value={lineQtys[item.id] ?? "0"}
                            onChange={(e) =>
                              setLineQtys((prev) => ({ ...prev, [item.id]: e.target.value }))
                            }
                          />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          <div className="modal-footer">
            <button type="button" className="btn btn-secondary" onClick={onClose} disabled={saving}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={saving}>
              <PackageCheck size={15} /> {saving ? "Posting Delivery..." : "Post Delivery & Issue Stock"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
