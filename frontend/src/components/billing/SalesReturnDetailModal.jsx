import { X } from "lucide-react";
import { formatCurrency, formatPrice, formatQuantity } from "../../utils/formatters";

export default function SalesReturnDetailModal({ salesReturn, onClose, onIssueRefund }) {
  if (!salesReturn) return null;

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 880 }}>
        <div className="modal-header">
          <h3>
            Sales Return Details — {salesReturn.return_number}
            {salesReturn.credit_note_number ? ` (${salesReturn.credit_note_number})` : ""}
          </h3>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="modal-body" style={{ gap: 14 }}>
          <div className="form-grid-3">
            <div className="kpi-card">
              <div className="kpi-label">Return Value</div>
              <div className="kpi-value num" style={{ fontSize: "1.05rem" }}>
                {formatCurrency(salesReturn.total_return_amount)}
              </div>
              <div className="kpi-sub">
                Invoice {salesReturn.original_invoice_number} ({salesReturn.original_invoice_date})
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Settled (Refund + Credit)</div>
              <div className="kpi-value num" style={{ fontSize: "1.05rem" }}>
                {formatCurrency(
                  Number(salesReturn.cash_refunded_amount || 0) +
                    Number(salesReturn.credited_amount || 0)
                )}
              </div>
              <div className="kpi-sub">
                Refund Status: <strong>{salesReturn.refund_status}</strong>
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Remaining Credit Available</div>
              <div className="kpi-value num" style={{ fontSize: "1.05rem" }}>
                {formatCurrency(salesReturn.unsettled_amount)}
              </div>
              <div className="kpi-sub">
                GST Treatment: <strong>{salesReturn.gst_credit_note_treatment}</strong>
              </div>
            </div>
          </div>

          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              gap: 16,
              fontSize: "0.82rem",
              color: "var(--text-muted)",
            }}
          >
            <span>
              Customer: <strong>{salesReturn.customer_name_snapshot}</strong>
            </span>
            <span>
              Return Date: <strong>{salesReturn.return_date}</strong>
            </span>
            <span>
              Reason: <strong>{salesReturn.reason}</strong>
            </span>
            {salesReturn.return_journal_entry_number && (
              <span>
                Return JE: <strong>{salesReturn.return_journal_entry_number}</strong>
              </span>
            )}
            {salesReturn.cogs_journal_entry_number && (
              <span>
                COGS/Stock JE: <strong>{salesReturn.cogs_journal_entry_number}</strong>
              </span>
            )}
          </div>

          <div>
            <h4 style={{ margin: "0 0 8px", fontSize: "0.88rem" }}>Returned Items &amp; Disposition</h4>
            <div className="table-wrap" style={{ border: "1px solid var(--border-subtle)", borderRadius: 6 }}>
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Product</th>
                    <th>Batch</th>
                    <th>Disposition</th>
                    <th className="text-right">Qty</th>
                    <th className="text-right">Rate (₹)</th>
                    <th className="text-right">Taxable (₹)</th>
                    <th className="text-right">GST (₹)</th>
                    <th className="text-right">Total (₹)</th>
                    <th className="text-right">WAC Cost (₹)</th>
                  </tr>
                </thead>
                <tbody>
                  {(salesReturn.items || []).map((it) => (
                    <tr key={it.id}>
                      <td className="num">{it.line_number}</td>
                      <td>
                        <div style={{ fontWeight: 500 }}>{it.product_name_snapshot}</div>
                        <div style={{ fontSize: "0.73rem", color: "var(--text-muted)" }}>
                          {it.product_sku_snapshot}
                        </div>
                      </td>
                      <td>{it.batch_number_snapshot || "—"}</td>
                      <td>
                        <span
                          className={`badge ${
                            it.disposition === "RESTOCK"
                              ? "badge-success"
                              : it.disposition === "QUARANTINE"
                                ? "badge-warn"
                                : "badge-danger"
                          }`}
                        >
                          {it.disposition}
                        </span>
                      </td>
                      <td className="text-right num">
                        {formatQuantity(it.return_qty)} {it.entered_uom}
                      </td>
                      <td className="text-right num">{formatPrice(it.unit_price_snapshot)}</td>
                      <td className="text-right num">{formatPrice(it.taxable_amount)}</td>
                      <td className="text-right num">{formatPrice(it.tax_amount)}</td>
                      <td className="text-right num">
                        <strong>{formatPrice(it.line_total)}</strong>
                      </td>
                      <td className="text-right num">{formatPrice(it.inventory_cost_value)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div>
            <h4 style={{ margin: "0 0 8px", fontSize: "0.88rem" }}>
              Refund &amp; Customer Credit Settlements
            </h4>
            <div className="table-wrap" style={{ border: "1px solid var(--border-subtle)", borderRadius: 6 }}>
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>Refund No.</th>
                    <th>Date</th>
                    <th>Settlement Type</th>
                    <th>Mode</th>
                    <th>Reference</th>
                    <th>Journal No.</th>
                    <th className="text-right">Amount (₹)</th>
                  </tr>
                </thead>
                <tbody>
                  {!salesReturn.refunds?.length ? (
                    <tr>
                      <td colSpan={7} className="empty-state">
                        No refunds or customer credit settlements recorded yet.
                      </td>
                    </tr>
                  ) : (
                    salesReturn.refunds.map((rf) => (
                      <tr key={rf.id}>
                        <td className="num">
                          <strong>{rf.refund_number}</strong>
                        </td>
                        <td>{rf.refund_date}</td>
                        <td>{rf.settlement_type}</td>
                        <td>{rf.payment_mode}</td>
                        <td>{rf.reference_number || rf.invoice_number || "—"}</td>
                        <td className="num">{rf.journal_entry_number || "—"}</td>
                        <td className="text-right num">
                          <strong>{formatPrice(rf.amount)}</strong>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>

        <div className="modal-footer">
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            Close
          </button>
          {salesReturn.status === "POSTED" &&
            Number(salesReturn.unsettled_amount) > 0 &&
            onIssueRefund && (
              <button type="button" className="btn btn-primary" onClick={onIssueRefund}>
                Issue Refund / Customer Credit
              </button>
            )}
        </div>
      </div>
    </div>
  );
}
