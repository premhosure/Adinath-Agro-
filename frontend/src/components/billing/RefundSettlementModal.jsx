import { useEffect, useState } from "react";
import { AlertCircle, X } from "lucide-react";
import { apiRequest } from "../../api/client";
import { formatCurrency } from "../../utils/formatters";

export default function RefundSettlementModal({ salesReturn, onClose, onSaved }) {
  const [settlementType, setSettlementType] = useState("CASH_REFUND");
  const [amount, setAmount] = useState(String(salesReturn?.unsettled_amount ?? "0.00"));
  const [refundDate, setRefundDate] = useState(new Date().toISOString().slice(0, 10));
  const [bankAccounts, setBankAccounts] = useState([]);
  const [bankAccountId, setBankAccountId] = useState("");
  const [openInvoices, setOpenInvoices] = useState([]);
  const [targetInvoiceId, setTargetInvoiceId] = useState(salesReturn?.invoice_id || "");
  const [referenceNumber, setReferenceNumber] = useState("");
  const [notes, setNotes] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    (async () => {
      try {
        const [banks, invRes] = await Promise.all([
          apiRequest("/api/accounting/bank-accounts").catch(() => []),
          apiRequest("/api/billing/invoices", {
            params: {
              customer_id: salesReturn.customer_id,
              financial_status: "POSTED",
              page: 1,
              page_size: 50,
            },
          }).catch(() => ({ items: [] })),
        ]);
        setBankAccounts(banks || []);
        if (banks?.length) setBankAccountId(banks[0].id);
        setOpenInvoices(
          (invRes?.items || []).filter((inv) => Number(inv.outstanding_amount || 0) > 0)
        );
      } catch {
        // Ignore dropdown load errors; manual settlement still works
      }
    })();
  }, [salesReturn.customer_id]);

  async function handleSubmit(e) {
    e.preventDefault();
    setError("");
    const amt = Number(amount || 0);
    if (amt <= 0) {
      setError("Settlement amount must be positive.");
      return;
    }
    if (amt > Number(salesReturn.unsettled_amount || 0) + 0.001) {
      setError("Settlement amount cannot exceed remaining unsettled return credit.");
      return;
    }
    setSaving(true);
    try {
      const idemKey =
        typeof crypto !== "undefined" && crypto.randomUUID
          ? `rf-${crypto.randomUUID()}`
          : `rf-${Date.now()}`;
      const res = await apiRequest("/api/billing/refunds", {
        method: "POST",
        headers: { "Idempotency-Key": idemKey },
        body: {
          sales_return_id: salesReturn.id,
          refund_date: refundDate,
          settlement_type: settlementType,
          amount: amt.toFixed(2),
          target_invoice_id:
            settlementType === "CREDIT_TO_INVOICE" ? targetInvoiceId || null : null,
          bank_account_id:
            settlementType === "BANK_REFUND" || settlementType === "UPI_REFUND"
              ? bankAccountId || null
              : null,
          reference_number: referenceNumber.trim() || null,
          notes: notes.trim() || null,
          idempotency_key: idemKey,
        },
      });
      onSaved(res);
    } catch (err) {
      setError(err.message || "Unable to process customer refund settlement.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 620 }}>
        <div className="modal-header">
          <h3>Issue Refund / Credit — {salesReturn.return_number}</h3>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <form onSubmit={handleSubmit}>
          <div className="modal-body" style={{ gap: 12 }}>
            {error && (
              <div className="alert alert-error">
                <AlertCircle size={16} />
                <span>{error}</span>
              </div>
            )}

            <div className="form-grid-3">
              <div className="kpi-card">
                <div className="kpi-label">Total Return</div>
                <div className="kpi-value num" style={{ fontSize: "1rem" }}>
                  {formatCurrency(salesReturn.total_return_amount)}
                </div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Customer</div>
                <div style={{ fontWeight: 600, fontSize: "0.9rem" }}>
                  {salesReturn.customer_name_snapshot}
                </div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Eligible Unsettled Credit</div>
                <div className="kpi-value num" style={{ fontSize: "1rem", color: "var(--navy)" }}>
                  {formatCurrency(salesReturn.unsettled_amount)}
                </div>
              </div>
            </div>

            <div className="form-grid-2">
              <div className="field">
                <label>Settlement Method *</label>
                <select
                  className="select"
                  value={settlementType}
                  onChange={(e) => setSettlementType(e.target.value)}
                >
                  <option value="CASH_REFUND">Cash Refund</option>
                  <option value="BANK_REFUND">Bank Transfer Refund</option>
                  <option value="UPI_REFUND">UPI Refund</option>
                  <option value="CREDIT_TO_INVOICE">Credit Against Open Invoice Balance</option>
                  <option value="FUTURE_ADVANCE_CREDIT">Credit Available for Future Invoices</option>
                </select>
              </div>
              <div className="field">
                <label>Amount (₹) *</label>
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  max={salesReturn.unsettled_amount}
                  className="input num"
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                  required
                />
              </div>
            </div>

            <div className="form-grid-2">
              <div className="field">
                <label>Settlement Date *</label>
                <input
                  type="date"
                  className="input"
                  value={refundDate}
                  onChange={(e) => setRefundDate(e.target.value)}
                  required
                />
              </div>
              <div className="field">
                <label>Reference / UTR / Voucher No.</label>
                <input
                  className="input"
                  value={referenceNumber}
                  onChange={(e) => setReferenceNumber(e.target.value)}
                  placeholder="Optional ref no."
                />
              </div>
            </div>

            {(settlementType === "BANK_REFUND" || settlementType === "UPI_REFUND") && (
              <div className="field">
                <label>Paid From Bank Account (Optional)</label>
                <select
                  className="select"
                  value={bankAccountId}
                  onChange={(e) => setBankAccountId(e.target.value)}
                >
                  <option value="">Default Bank Control (1020)</option>
                  {bankAccounts.map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.account_name} — {b.bank_name} ({formatCurrency(b.current_balance)})
                    </option>
                  ))}
                </select>
              </div>
            )}

            {settlementType === "CREDIT_TO_INVOICE" && (
              <div className="field">
                <label>Target Open Invoice *</label>
                <select
                  className="select"
                  value={targetInvoiceId}
                  onChange={(e) => setTargetInvoiceId(e.target.value)}
                  required
                >
                  <option value="">Select customer open invoice...</option>
                  {openInvoices.map((inv) => (
                    <option key={inv.id} value={inv.id}>
                      {inv.invoice_number} — Open: {formatCurrency(inv.outstanding_amount)}
                    </option>
                  ))}
                </select>
              </div>
            )}

            <div className="field">
              <label>Notes</label>
              <input
                className="input"
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                placeholder="Optional refund / credit settlement notes"
              />
            </div>
          </div>

          <div className="modal-footer">
            <button type="button" className="btn btn-secondary" onClick={onClose} disabled={saving}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={saving}>
              {saving ? "Recording..." : "Confirm Settlement"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
