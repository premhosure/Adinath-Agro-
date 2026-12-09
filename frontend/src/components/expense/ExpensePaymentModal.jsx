import { useState } from "react";
import { AlertCircle, X } from "lucide-react";
import { apiRequest } from "../../api/client";
import { formatCurrency } from "../../utils/formatters";

export default function ExpensePaymentModal({
  expense,
  bankAccounts = [],
  onClose,
  onSaved,
}) {
  const [paymentDate, setPaymentDate] = useState(new Date().toISOString().slice(0, 10));
  const [paymentMode, setPaymentMode] = useState("CASH");
  const [amount, setAmount] = useState(String(expense?.outstanding_amount ?? "0.00"));
  const [bankAccountId, setBankAccountId] = useState(bankAccounts[0]?.id || "");
  const [referenceNumber, setReferenceNumber] = useState("");
  const [notes, setNotes] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [idemKey] = useState(() =>
    typeof crypto !== "undefined" && crypto.randomUUID
      ? `epay-${crypto.randomUUID()}`
      : `epay-${Date.now()}`
  );

  async function handleSubmit(e) {
    e.preventDefault();
    setError("");
    const amt = Number(amount || 0);
    if (amt <= 0) {
      setError("Payment amount must be positive.");
      return;
    }
    if (amt > Number(expense.outstanding_amount || 0) + 0.001) {
      setError("Payment amount cannot exceed remaining outstanding balance.");
      return;
    }

    setSaving(true);
    try {
      const pay = await apiRequest("/api/expenses/payments", {
        method: "POST",
        headers: { "Idempotency-Key": idemKey },
        body: {
          expense_id: expense.id,
          payment_date: paymentDate,
          payment_mode: paymentMode,
          amount: amt.toFixed(2),
          bank_account_id: paymentMode !== "CASH" && bankAccountId ? bankAccountId : null,
          reference_number: referenceNumber.trim() || null,
          notes: notes.trim() || null,
          idempotency_key: idemKey,
        },
      });
      onSaved(pay);
    } catch (err) {
      setError(err.message || "Unable to record expense payment.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 600 }}>
        <div className="modal-header">
          <h3>Record Payment — {expense.expense_number}</h3>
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
                <div className="kpi-label">Total Expense</div>
                <div className="kpi-value num" style={{ fontSize: "1rem" }}>
                  {formatCurrency(expense.total_amount)}
                </div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Already Paid</div>
                <div className="kpi-value num" style={{ fontSize: "1rem" }}>
                  {formatCurrency(expense.paid_amount)}
                </div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Outstanding Payable</div>
                <div className="kpi-value num" style={{ fontSize: "1rem", color: "#b91c1c" }}>
                  {formatCurrency(expense.outstanding_amount)}
                </div>
              </div>
            </div>

            <div className="form-grid-2">
              <div className="field">
                <label>Payment Date *</label>
                <input
                  type="date"
                  className="input"
                  value={paymentDate}
                  onChange={(e) => setPaymentDate(e.target.value)}
                  required
                />
              </div>
              <div className="field">
                <label>Payment Mode *</label>
                <select
                  className="select"
                  value={paymentMode}
                  onChange={(e) => setPaymentMode(e.target.value)}
                >
                  <option value="CASH">Cash (1010)</option>
                  <option value="UPI">UPI</option>
                  <option value="BANK">Bank Transfer / NEFT / RTGS</option>
                  <option value="CHEQUE">Cheque</option>
                  <option value="OTHER">Other</option>
                </select>
              </div>
            </div>

            <div className="form-grid-2">
              <div className="field">
                <label>Amount (₹) *</label>
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  max={expense.outstanding_amount}
                  className="input num"
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                  required
                />
              </div>
              <div className="field">
                <label>Reference / UTR / Cheque No.</label>
                <input
                  className="input"
                  value={referenceNumber}
                  onChange={(e) => setReferenceNumber(e.target.value)}
                  placeholder="Optional reference number"
                />
              </div>
            </div>

            {paymentMode !== "CASH" && (
              <div className="field">
                <label>Paid From Bank Account</label>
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

            <div className="field">
              <label>Notes</label>
              <input
                className="input"
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                placeholder="Optional payment note"
              />
            </div>
          </div>

          <div className="modal-footer">
            <button type="button" className="btn btn-secondary" onClick={onClose} disabled={saving}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={saving}>
              {saving ? "Recording..." : "Save Payment"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
