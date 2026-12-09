import { useEffect, useState } from "react";
import { Printer, RotateCcw, X } from "lucide-react";
import { apiRequest } from "../../api/client";
import { formatCurrency, formatPrice, formatQuantity } from "../../utils/formatters";

export default function ExpensePrintModal({
  expenseId,
  canPay = false,
  canReverse = false,
  onClose,
  onRecordPayment,
  onChanged,
}) {
  const [data, setData] = useState(null);
  const [detail, setDetail] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busyPaymentId, setBusyPaymentId] = useState(null);

  useEffect(() => {
    let active = true;
    (async () => {
      setLoading(true);
      try {
        const [printRes, detailRes] = await Promise.all([
          apiRequest(`/api/expenses/${expenseId}/print`),
          apiRequest(`/api/expenses/${expenseId}`),
        ]);
        if (!active) return;
        setData(printRes);
        setDetail(detailRes);
      } catch (err) {
        if (active) setError(err.message || "Failed to load expense voucher.");
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [expenseId]);

  async function handleReversePayment(payment) {
    setBusyPaymentId(payment.id);
    setError("");
    try {
      await apiRequest(`/api/expenses/payments/${payment.id}/reverse`, {
        method: "POST",
        body: { reason: "Reversed from expense voucher details" },
      });
      const [printRes, detailRes] = await Promise.all([
        apiRequest(`/api/expenses/${expenseId}/print`),
        apiRequest(`/api/expenses/${expenseId}`),
      ]);
      setData(printRes);
      setDetail(detailRes);
      if (onChanged) await onChanged();
    } catch (err) {
      setError(err.message || "Unable to reverse expense payment.");
    } finally {
      setBusyPaymentId(null);
    }
  }

  const shop = data?.shop;
  const exp = data?.expense;

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 920 }}>
        <div className="modal-header no-print">
          <h3>Expense Details &amp; Voucher — {exp?.expense_number || ""}</h3>
          <div className="header-actions">
            {exp?.status === "POSTED" && Number(exp.outstanding_amount) > 0 && canPay && onRecordPayment && (
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => onRecordPayment(exp)}
              >
                Record Payment
              </button>
            )}
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={() => window.print()}
              disabled={!exp}
            >
              <Printer size={14} /> Print Voucher
            </button>
            <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
              <X size={16} />
            </button>
          </div>
        </div>

        <div className="modal-body">
          {error && <div className="alert alert-error">{error}</div>}
          {loading || !exp ? (
            <div className="empty-state">Loading expense voucher...</div>
          ) : (
            <>
              <div className="invoice-a4-sheet printable-invoice-area">
                <div className="invoice-a4-header">
                  <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                    <img
                      src="/adinath-logo.webp"
                      alt="Adinath Agro Service"
                      style={{ height: 54, objectFit: "contain" }}
                    />
                  </div>
                  <div>
                    <h2 style={{ margin: 0, fontSize: "1.22rem", color: "#123B63" }}>
                      {shop?.shop_name || "ADINATH AGRO SERVICE"}
                    </h2>
                    {shop?.address && (
                      <div style={{ fontSize: "0.82rem", color: "#475569" }}>{shop.address}</div>
                    )}
                    <div style={{ fontSize: "0.82rem", color: "#475569" }}>
                      {[shop?.phone ? `Phone: ${shop.phone}` : null, shop?.gstin ? `GSTIN: ${shop.gstin}` : null]
                        .filter(Boolean)
                        .join(" | ")}
                    </div>
                  </div>
                </div>

                <div className="invoice-a4-badge-row">
                  <span className="invoice-a4-badge">EXPENSE VOUCHER</span>
                </div>

                <div className="invoice-a4-meta">
                  <div>
                    <div style={{ fontWeight: 700, marginBottom: 4 }}>Paid To / Payee:</div>
                    <div style={{ fontWeight: 600 }}>{exp.paid_to}</div>
                    <div>Category: {exp.category_name} ({exp.account_code})</div>
                    <div>Description: {exp.description}</div>
                    {exp.reference_number && <div>Bill / Ref No.: {exp.reference_number}</div>}
                  </div>
                  <div style={{ textAlign: "right" }}>
                    <div>
                      <strong>Voucher No.:</strong> {exp.expense_number}
                    </div>
                    <div>
                      <strong>Date:</strong> {exp.expense_date}
                    </div>
                    <div>
                      <strong>Status:</strong> {exp.status} · {exp.payment_status}
                      {exp.approval_status === "APPROVED" ? " · APPROVED" : ""}
                    </div>
                    <div>
                      <strong>GL Journal:</strong> {exp.journal_entry_number || "Not Posted"}
                    </div>
                    {exp.reversal_reason && (
                      <div style={{ color: "#b91c1c" }}>
                        <strong>Reversal Reason:</strong> {exp.reversal_reason}
                      </div>
                    )}
                  </div>
                </div>

                <table className="erp-table" style={{ marginTop: 12 }}>
                  <thead>
                    <tr>
                      <th>#</th>
                      <th>Line Description</th>
                      <th>Category</th>
                      <th className="text-right">Qty</th>
                      <th className="text-right">Rate (₹)</th>
                      <th className="text-right">Disc (₹)</th>
                      <th className="text-right">GST</th>
                      <th className="text-right">Total (₹)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(exp.items || []).map((it) => (
                      <tr key={it.id}>
                        <td className="num">{it.line_number}</td>
                        <td>{it.description}</td>
                        <td>{it.category_name}</td>
                        <td className="text-right num">{formatQuantity(it.quantity)}</td>
                        <td className="text-right num">{formatPrice(it.unit_price)}</td>
                        <td className="text-right num">{formatPrice(it.discount_amount)}</td>
                        <td className="text-right num">
                          {it.gst_rate}% ({formatPrice(it.gst_amount)})
                          {it.is_itc_eligible ? " ITC" : ""}
                        </td>
                        <td className="text-right num">
                          <strong>{formatPrice(it.total_amount)}</strong>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>

                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "1.2fr 1fr",
                    gap: 20,
                    marginTop: 14,
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 700, fontSize: "0.82rem", marginBottom: 4 }}>
                      Amount in Words:
                    </div>
                    <div className="amount-words-box">{data.amount_in_words}</div>
                    <div style={{ fontSize: "0.78rem", color: "#475569", marginTop: 8 }}>
                      ITC Eligible GST: {formatCurrency(exp.itc_eligible_gst_amount)} · Non-ITC GST (Expensed):{" "}
                      {formatCurrency(exp.non_itc_gst_amount)}
                    </div>
                  </div>
                  <div
                    style={{
                      border: "1px solid var(--border-subtle)",
                      borderRadius: 6,
                      padding: 10,
                    }}
                  >
                    <div className="summary-row">
                      <span>Taxable Subtotal</span>
                      <span className="num">{formatCurrency(exp.taxable_amount)}</span>
                    </div>
                    <div className="summary-row">
                      <span>Discounts</span>
                      <span className="num">-{formatCurrency(exp.discount_total)}</span>
                    </div>
                    <div className="summary-row">
                      <span>GST Total</span>
                      <span className="num">{formatCurrency(exp.gst_amount)}</span>
                    </div>
                    <div className="summary-row grand">
                      <span>Grand Total</span>
                      <span className="num">{formatCurrency(exp.total_amount)}</span>
                    </div>
                    <div className="summary-row">
                      <span>Amount Paid</span>
                      <span className="num">{formatCurrency(exp.paid_amount)}</span>
                    </div>
                    <div className="summary-row" style={{ borderBottom: "none", fontWeight: 700 }}>
                      <span>Outstanding Payable</span>
                      <span className="num">{formatCurrency(exp.outstanding_amount)}</span>
                    </div>
                  </div>
                </div>

                <div className="invoice-a4-footer">
                  <div style={{ fontSize: "0.8rem", color: "#475569" }}>
                    {exp.notes || "Verified Operating Expense Voucher"}
                  </div>
                  <div style={{ textAlign: "center", minWidth: 160 }}>
                    <div
                      style={{
                        borderTop: "1px solid #334155",
                        paddingTop: 4,
                        fontSize: "0.8rem",
                      }}
                    >
                      Authorized Signature
                    </div>
                  </div>
                </div>
              </div>

              {detail?.attachment_data && (
                <div className="card no-print" style={{ padding: 12, marginTop: 12 }}>
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                    }}
                  >
                    <strong>Attached Bill Document: {detail.attachment_name || "Attachment"}</strong>
                    <a
                      href={detail.attachment_data}
                      download={detail.attachment_name || "expense-bill"}
                      className="btn btn-secondary btn-sm"
                    >
                      Download Attachment
                    </a>
                  </div>
                </div>
              )}

              <div className="card no-print" style={{ padding: 12, marginTop: 12 }}>
                <h4 style={{ margin: "0 0 8px", fontSize: "0.88rem" }}>Payment History</h4>
                <table className="erp-table">
                  <thead>
                    <tr>
                      <th>Payment No.</th>
                      <th>Date</th>
                      <th>Mode</th>
                      <th>Reference</th>
                      <th>Journal No.</th>
                      <th>Status</th>
                      <th className="text-right">Amount (₹)</th>
                      <th className="text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {!exp.payments?.length ? (
                      <tr>
                        <td colSpan={8} className="empty-state">
                          No payments recorded against this expense yet.
                        </td>
                      </tr>
                    ) : (
                      exp.payments.map((p) => (
                        <tr key={p.id}>
                          <td className="num">
                            <strong>{p.payment_number}</strong>
                          </td>
                          <td>{p.payment_date}</td>
                          <td>{p.payment_mode}</td>
                          <td>{p.reference_number || "—"}</td>
                          <td className="num">{p.journal_entry_number || "—"}</td>
                          <td>
                            <span
                              className={`badge ${
                                p.status === "POSTED" ? "badge-success" : "badge-neutral"
                              }`}
                            >
                              {p.status}
                            </span>
                          </td>
                          <td className="text-right num">
                            <strong>{formatPrice(p.amount)}</strong>
                          </td>
                          <td className="text-right">
                            {p.status === "POSTED" && canReverse && (
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                disabled={busyPaymentId === p.id}
                                onClick={() => handleReversePayment(p)}
                                title="Reverse Payment"
                              >
                                <RotateCcw size={13} />
                              </button>
                            )}
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
