import { useState } from "react";
import { AlertCircle, Plus, Trash2, X } from "lucide-react";
import { apiRequest } from "../../api/client";
import { formatCurrency } from "../../utils/formatters";

export default function ReceiptPaymentModal({ invoice, onClose, onSaved }) {
  const [receiptDate, setReceiptDate] = useState(new Date().toISOString().slice(0, 10));
  const [legs, setLegs] = useState([
    {
      payment_mode: "CASH",
      amount: String(invoice?.outstanding_amount ?? "0.00"),
      reference_number: "",
      notes: "",
    },
  ]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const splitSum = legs.reduce((acc, l) => acc + Number(l.amount || 0), 0);
  const hasPendingMode = legs.some((l) => l.payment_mode === "UPI" || l.payment_mode === "CHEQUE");

  function addLeg() {
    const remaining = Math.max(0, Number(invoice.outstanding_amount) - splitSum);
    setLegs((prev) => [
      ...prev,
      {
        payment_mode: "UPI",
        amount: remaining > 0 ? remaining.toFixed(2) : "0.00",
        reference_number: "",
        notes: "",
      },
    ]);
  }

  function updateLeg(idx, field, val) {
    setLegs((prev) => prev.map((l, i) => (i === idx ? { ...l, [field]: val } : l)));
  }

  function removeLeg(idx) {
    if (legs.length <= 1) return;
    setLegs((prev) => prev.filter((_, i) => i !== idx));
  }

  async function handleSubmit(e) {
    e.preventDefault();
    setError("");
    if (splitSum <= 0) {
      setError("Total payment amount must be positive.");
      return;
    }
    if (splitSum > Number(invoice.outstanding_amount) + 0.001) {
      setError("Split payment sum cannot exceed invoice outstanding balance.");
      return;
    }

    setSaving(true);
    try {
      const idemKey =
        typeof crypto !== "undefined" && crypto.randomUUID
          ? `rec-${crypto.randomUUID()}`
          : `rec-${Date.now()}`;
      if (legs.length === 1) {
        const leg = legs[0];
        await apiRequest("/api/billing/receipts", {
          method: "POST",
          headers: { "Idempotency-Key": idemKey },
          body: {
            customer_id: invoice.customer_id,
            receipt_date: receiptDate,
            payment_mode: leg.payment_mode,
            reference_number: leg.reference_number.trim() || null,
            total_amount: Number(leg.amount).toFixed(2),
            notes: leg.notes.trim() || null,
            idempotency_key: idemKey,
            allocations: [
              {
                invoice_id: invoice.id,
                allocated_amount: Number(leg.amount).toFixed(2),
              },
            ],
          },
        });
      } else {
        await apiRequest("/api/billing/receipts/split", {
          method: "POST",
          headers: { "Idempotency-Key": idemKey },
          body: {
            customer_id: invoice.customer_id,
            invoice_id: invoice.id,
            receipt_date: receiptDate,
            idempotency_key: idemKey,
            legs: legs.map((leg) => ({
              payment_mode: leg.payment_mode,
              amount: Number(leg.amount).toFixed(2),
              reference_number: leg.reference_number.trim() || null,
              notes: leg.notes.trim() || null,
            })),
          },
        });
      }
      onSaved();
    } catch (err) {
      setError(err.message || "Payment recording failed.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 680 }}>
        <div className="modal-header">
          <h3>Record Payment — {invoice?.invoice_number}</h3>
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

            <div className="form-grid-3">
              <div className="kpi-card">
                <div className="kpi-label">Invoice Total</div>
                <div className="kpi-value num" style={{ fontSize: "1.05rem" }}>
                  {formatCurrency(invoice?.grand_total)}
                </div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Already Received</div>
                <div className="kpi-value num" style={{ fontSize: "1.05rem" }}>
                  {formatCurrency(invoice?.amount_received)}
                </div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Outstanding Balance</div>
                <div className="kpi-value num" style={{ fontSize: "1.05rem" }}>
                  {formatCurrency(invoice?.outstanding_amount)}
                </div>
              </div>
            </div>

            {hasPendingMode && (
              <div className="alert" style={{ background: "#fffbeb", color: "#92400e", border: "1px solid #fcd34d" }}>
                <span>
                  Offline UPI and Cheque legs are recorded as <strong>PENDING VERIFICATION</strong>{" "}
                  and do not reduce invoice receivable until confirmed in Receipts.
                </span>
              </div>
            )}

            <div className="form-grid-2" style={{ alignItems: "end" }}>
              <div className="field">
                <label>Receipt Date *</label>
                <input
                  type="date"
                  className="input"
                  value={receiptDate}
                  onChange={(e) => setReceiptDate(e.target.value)}
                  required
                />
              </div>
              <div style={{ display: "flex", justifyContent: "flex-end" }}>
                <button type="button" className="btn btn-secondary btn-sm" onClick={addLeg}>
                  <Plus size={14} /> Add Split Payment Leg
                </button>
              </div>
            </div>

            {legs.map((leg, idx) => (
              <div
                key={idx}
                className="card"
                style={{ padding: 12, background: "var(--bg-subtle)", gap: 10 }}
              >
                <div className="form-grid-3">
                  <div className="field">
                    <label>Payment Mode *</label>
                    <select
                      className="select"
                      value={leg.payment_mode}
                      onChange={(e) => updateLeg(idx, "payment_mode", e.target.value)}
                    >
                      <option value="CASH">Cash (Immediate Confirmed)</option>
                      <option value="UPI">UPI (Offline Verification Required)</option>
                      <option value="BANK">Bank Transfer / NEFT / RTGS</option>
                      <option value="CHEQUE">Cheque (Pending Verification)</option>
                      <option value="OTHER">Other</option>
                    </select>
                  </div>
                  <div className="field">
                    <label>Amount (₹) *</label>
                    <input
                      type="number"
                      step="0.01"
                      min="0.01"
                      className="input num"
                      value={leg.amount}
                      onChange={(e) => updateLeg(idx, "amount", e.target.value)}
                      required
                    />
                  </div>
                  <div className="field">
                    <label>Reference / UTR / Cheque No.</label>
                    <div style={{ display: "flex", gap: 6 }}>
                      <input
                        className="input"
                        value={leg.reference_number}
                        onChange={(e) => updateLeg(idx, "reference_number", e.target.value)}
                        placeholder="Optional ref no."
                      />
                      {legs.length > 1 && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => removeLeg(idx)}
                          title="Remove leg"
                        >
                          <Trash2 size={14} />
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            ))}

            <div className="summary-row" style={{ borderBottom: "none", fontWeight: 600 }}>
              <span>Total Receipt Entry</span>
              <span className="num">{formatCurrency(splitSum)}</span>
            </div>
          </div>

          <div className="modal-footer">
            <button type="button" className="btn btn-secondary" onClick={onClose} disabled={saving}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={saving}>
              {saving ? "Recording..." : "Save Payment Receipt"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
