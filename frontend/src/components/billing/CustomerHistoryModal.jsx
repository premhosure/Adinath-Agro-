import { useCallback, useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Loader2, X } from "lucide-react";
import { apiRequest } from "../../api/client";
import { formatCurrency, formatPrice } from "../../utils/formatters";

export default function CustomerHistoryModal({ customerId, onClose, onChanged }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");
  const [allocReceipt, setAllocReceipt] = useState(null);
  const [allocInvoiceId, setAllocInvoiceId] = useState("");
  const [allocAmount, setAllocAmount] = useState("");
  const [busy, setBusy] = useState(false);

  const loadHistory = useCallback(async () => {
    if (!customerId) return;
    setLoading(true);
    setError("");
    try {
      const res = await apiRequest(`/api/billing/customers/${customerId}/history`);
      setData(res);
    } catch (err) {
      setError(err.message || "Failed to load customer history.");
    } finally {
      setLoading(false);
    }
  }, [customerId]);

  useEffect(() => {
    loadHistory();
  }, [loadHistory]);

  const openInvoices = (data?.invoices || []).filter(
    (inv) => inv.financial_status === "POSTED" && Number(inv.outstanding_amount) > 0
  );

  async function handleAllocateSubmit(e) {
    e.preventDefault();
    if (!allocReceipt || !allocInvoiceId) return;
    setBusy(true);
    setError("");
    setSuccessMsg("");
    try {
      await apiRequest(`/api/billing/receipts/${allocReceipt.id}/allocate`, {
        method: "POST",
        body: {
          allocations: [
            {
              invoice_id: allocInvoiceId,
              allocated_amount: Number(allocAmount).toFixed(2),
            },
          ],
        },
      });
      setAllocReceipt(null);
      setSuccessMsg("Advance allocated to invoice.");
      await loadHistory();
      if (onChanged) onChanged();
    } catch (err) {
      setError(err.message || "Failed to allocate customer advance.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 860 }}>
        <div className="modal-header">
          <h3>
            Customer History
            {data?.customer ? ` — ${data.customer.name} (${data.customer.customer_code})` : ""}
          </h3>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          {error && (
            <div className="alert alert-error">
              <AlertCircle size={16} />
              <span>{error}</span>
            </div>
          )}
          {successMsg && (
            <div className="alert alert-success">
              <CheckCircle2 size={16} />
              <span>{successMsg}</span>
            </div>
          )}

          {loading ? (
            <div className="empty-state">
              <span className="loading-inline">
                <Loader2 size={16} className="spin" /> Loading customer history...
              </span>
            </div>
          ) : (
            data && (
              <>
                <div className="form-grid-3">
                  <div className="kpi-card">
                    <div className="kpi-label">Credit Limit</div>
                    <div className="kpi-value num" style={{ fontSize: "1.1rem" }}>
                      {formatCurrency(data.customer.credit_limit)}
                    </div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Outstanding Receivables</div>
                    <div className="kpi-value num" style={{ fontSize: "1.1rem" }}>
                      {formatCurrency(data.customer.outstanding_balance)}
                    </div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Unallocated Advance</div>
                    <div className="kpi-value num" style={{ fontSize: "1.1rem" }}>
                      {formatCurrency(data.customer.unallocated_advance)}
                    </div>
                  </div>
                </div>

                {allocReceipt && (
                  <form
                    onSubmit={handleAllocateSubmit}
                    className="card"
                    style={{ padding: 12, background: "#eef4fb" }}
                  >
                    <div style={{ fontWeight: 600, marginBottom: 8 }}>
                      Allocate Advance {allocReceipt.receipt_number} (Available:{" "}
                      {formatCurrency(allocReceipt.unallocated_amount)})
                    </div>
                    <div className="form-grid-3">
                      <div className="field">
                        <label>Target Invoice *</label>
                        <select
                          className="select"
                          value={allocInvoiceId}
                          onChange={(e) => setAllocInvoiceId(e.target.value)}
                          required
                        >
                          <option value="">Select open invoice...</option>
                          {openInvoices.map((inv) => (
                            <option key={inv.id} value={inv.id}>
                              {inv.invoice_number} (Due {formatCurrency(inv.outstanding_amount)})
                            </option>
                          ))}
                        </select>
                      </div>
                      <div className="field">
                        <label>Allocate Amount (₹) *</label>
                        <input
                          type="number"
                          step="0.01"
                          min="0.01"
                          className="input num"
                          value={allocAmount}
                          onChange={(e) => setAllocAmount(e.target.value)}
                          required
                        />
                      </div>
                      <div className="header-actions" style={{ alignItems: "flex-end" }}>
                        <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>
                          Apply
                        </button>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => setAllocReceipt(null)}
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  </form>
                )}

                <div>
                  <h4 style={{ margin: "4px 0 8px" }}>Sales Invoices ({data.invoices.length})</h4>
                  <div className="table-wrap">
                    <table className="erp-table">
                      <thead>
                        <tr>
                          <th>Invoice No.</th>
                          <th>Date</th>
                          <th>Status</th>
                          <th>Payment</th>
                          <th>Delivery</th>
                          <th className="text-right">Total (₹)</th>
                          <th className="text-right">Outstanding (₹)</th>
                        </tr>
                      </thead>
                      <tbody>
                        {!data.invoices.length ? (
                          <tr>
                            <td colSpan={7} className="empty-state">
                              No invoices recorded for this customer.
                            </td>
                          </tr>
                        ) : (
                          data.invoices.map((inv) => (
                            <tr key={inv.id}>
                              <td className="num" style={{ fontWeight: 600 }}>
                                {inv.invoice_number}
                              </td>
                              <td>{inv.invoice_date}</td>
                              <td>{inv.financial_status}</td>
                              <td>{inv.payment_status}</td>
                              <td>{inv.delivery_status}</td>
                              <td className="text-right num">{formatPrice(inv.grand_total)}</td>
                              <td className="text-right num">
                                {formatPrice(inv.outstanding_amount)}
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div>
                  <h4 style={{ margin: "4px 0 8px" }}>
                    Receipts &amp; Advances ({data.receipts.length})
                  </h4>
                  <div className="table-wrap">
                    <table className="erp-table">
                      <thead>
                        <tr>
                          <th>Receipt No.</th>
                          <th>Date</th>
                          <th>Mode</th>
                          <th>Settlement</th>
                          <th className="text-right">Amount (₹)</th>
                          <th className="text-right">Unallocated (₹)</th>
                          <th className="text-right">Action</th>
                        </tr>
                      </thead>
                      <tbody>
                        {!data.receipts.length ? (
                          <tr>
                            <td colSpan={7} className="empty-state">
                              No receipts recorded for this customer.
                            </td>
                          </tr>
                        ) : (
                          data.receipts.map((rec) => (
                            <tr key={rec.id}>
                              <td className="num" style={{ fontWeight: 600 }}>
                                {rec.receipt_number}
                              </td>
                              <td>{rec.receipt_date}</td>
                              <td>{rec.payment_mode}</td>
                              <td>
                                <span
                                  className={`badge ${
                                    rec.settlement_status === "CONFIRMED"
                                      ? "badge-success"
                                      : "badge-warn"
                                  }`}
                                >
                                  {rec.settlement_status}
                                </span>
                              </td>
                              <td className="text-right num">{formatPrice(rec.total_amount)}</td>
                              <td className="text-right num">
                                {formatPrice(rec.unallocated_amount)}
                              </td>
                              <td className="text-right">
                                {rec.settlement_status === "CONFIRMED" &&
                                  Number(rec.unallocated_amount) > 0 &&
                                  openInvoices.length > 0 && (
                                    <button
                                      type="button"
                                      className="btn btn-secondary btn-sm"
                                      onClick={() => {
                                        const firstOpen = openInvoices[0];
                                        setAllocReceipt(rec);
                                        setAllocInvoiceId(firstOpen.id);
                                        setAllocAmount(
                                          String(
                                            Math.min(
                                              Number(rec.unallocated_amount),
                                              Number(firstOpen.outstanding_amount)
                                            )
                                          )
                                        );
                                      }}
                                    >
                                      Allocate
                                    </button>
                                  )}
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>
              </>
            )
          )}
        </div>

        <div className="modal-footer">
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
