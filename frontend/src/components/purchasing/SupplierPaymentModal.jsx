import { useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, X } from "lucide-react";
import { apiRequest } from "../../api/client";
import { formatPrice } from "../../utils/formatters";

export default function SupplierPaymentModal({
  isOpen,
  onClose,
  onSaved,
  suppliers = [],
  initialSupplierId = "",
  initialBill = null,
  allocatingPayment = null,
}) {
  const [supplierId, setSupplierId] = useState("");
  const [paymentDate, setPaymentDate] = useState(new Date().toISOString().slice(0, 10));
  const [paymentMode, setPaymentMode] = useState("BANK");
  const [bankAccountId, setBankAccountId] = useState("");
  const [bankAccounts, setBankAccounts] = useState([]);
  const [referenceNumber, setReferenceNumber] = useState("");
  const [totalAmount, setTotalAmount] = useState("");
  const [notes, setNotes] = useState("");
  const [openBills, setOpenBills] = useState([]);
  const [allocMap, setAllocMap] = useState({});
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
    setPaymentDate(today);
    setIdemKey(
      typeof crypto !== "undefined" && crypto.randomUUID
        ? crypto.randomUUID()
        : `spay-${Date.now()}-${Math.random().toString(16).slice(2)}`
    );

    if (allocatingPayment) {
      setSupplierId(allocatingPayment.supplier_id);
      setTotalAmount(String(Number(allocatingPayment.unallocated_amount || 0)));
      setPaymentMode(allocatingPayment.payment_mode || "BANK");
      setBankAccountId(allocatingPayment.bank_account_id || "");
      setReferenceNumber(allocatingPayment.reference_number || "");
      setNotes("");
      setAllocMap({});
    } else if (initialBill) {
      setSupplierId(initialBill.supplier_id);
      const out = String(Number(initialBill.outstanding_amount || 0));
      setTotalAmount(out);
      setAllocMap({ [initialBill.id]: out });
      setPaymentMode("BANK");
      setReferenceNumber("");
      setNotes(`Payment against ${initialBill.bill_number}`);
    } else {
      setSupplierId(initialSupplierId || suppliers[0]?.id || "");
      setTotalAmount("");
      setPaymentMode("BANK");
      setReferenceNumber("");
      setNotes("");
      setAllocMap({});
    }

    apiRequest("/api/purchasing/bank-accounts")
      .then((list) => {
        const active = (list || []).filter((acc) => acc.is_active);
        setBankAccounts(active);
        if (!allocatingPayment && active.length > 0) {
          setBankAccountId(active[0].id);
        }
      })
      .catch(() => setBankAccounts([]));
  }, [allocatingPayment, initialBill, initialSupplierId, isOpen, suppliers]);

  useEffect(() => {
    if (!isOpen || !supplierId) {
      setOpenBills([]);
      return;
    }
    apiRequest("/api/purchasing/bills", {
      params: { supplier_id: supplierId, status: "POSTED", page: 1, page_size: 100 },
    })
      .then((res) => {
        const unpaid = (res?.items || []).filter((b) => Number(b.outstanding_amount) > 0);
        setOpenBills(unpaid);
      })
      .catch(() => setOpenBills([]));
  }, [isOpen, supplierId]);

  const allocatedSum = useMemo(
    () =>
      Object.values(allocMap).reduce((sum, val) => {
        const n = Number(val);
        return sum + (Number.isFinite(n) && n > 0 ? n : 0);
      }, 0),
    [allocMap]
  );

  if (!isOpen) return null;

  async function handleSubmit(e) {
    e.preventDefault();
    if (submitLockRef.current) return;
    submitLockRef.current = true;
    setSubmitting(true);
    setError("");
    try {
      const allocations = Object.entries(allocMap)
        .filter(([, amt]) => Number(amt) > 0)
        .map(([bill_id, amount]) => ({ bill_id, amount: String(amount) }));

      if (allocatingPayment) {
        if (allocations.length === 0) {
          throw new Error("Specify at least one bill allocation amount.");
        }
        if (allocatedSum > Number(allocatingPayment.unallocated_amount || 0) + 0.001) {
          throw new Error("Total allocated amount exceeds remaining advance balance.");
        }
        const res = await apiRequest(`/api/purchasing/payments/${allocatingPayment.id}/allocate`, {
          method: "POST",
          headers: { "Idempotency-Key": idemKey },
          body: {
            allocation_date: paymentDate,
            idempotency_key: idemKey,
            allocations,
          },
        });
        await onSaved(res);
      } else {
        if (!supplierId) throw new Error("Please select a supplier.");
        const amtNum = Number(totalAmount);
        if (!Number.isFinite(amtNum) || amtNum <= 0) {
          throw new Error("Payment amount must be greater than zero.");
        }
        if (allocatedSum > amtNum + 0.001) {
          throw new Error("Allocated bill amounts cannot exceed total payment amount.");
        }
        const backendMode = paymentMode === "NEFT" || paymentMode === "RTGS" ? "BANK" : paymentMode;
        const cleanNotes = notes.trim();
        const taggedNotes =
          (paymentMode === "NEFT" || paymentMode === "RTGS") && !cleanNotes.toUpperCase().includes(paymentMode)
            ? `[${paymentMode}] ${cleanNotes}`.trim()
            : cleanNotes || null;

        const res = await apiRequest("/api/purchasing/payments", {
          method: "POST",
          headers: { "Idempotency-Key": idemKey },
          body: {
            supplier_id: supplierId,
            payment_date: paymentDate,
            payment_mode: backendMode,
            bank_account_id: backendMode === "CASH" ? null : bankAccountId || null,
            reference_number: referenceNumber.trim() || null,
            total_amount: String(totalAmount),
            notes: taggedNotes,
            idempotency_key: idemKey,
            allocations,
          },
        });
        await onSaved(res);
      }
      onClose();
    } catch (err) {
      setError(err.message || "Unable to record supplier payment.");
    } finally {
      submitLockRef.current = false;
      setSubmitting(false);
    }
  }

  const maxCap = Number(totalAmount || 0);
  const advanceRemaining = Math.max(0, maxCap - allocatedSum);

  return (
    <div className="modal-backdrop">
      <div className="modal-panel" style={{ maxWidth: 760 }}>
        <div className="modal-header">
          <h3>
            {allocatingPayment
              ? `Allocate Advance ${allocatingPayment.payment_number} (Unallocated: ₹${formatPrice(allocatingPayment.unallocated_amount)})`
              : "Record Supplier Payment / Advance"}
          </h3>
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
                  disabled={!!allocatingPayment || !!initialBill}
                  onChange={(e) => {
                    setSupplierId(e.target.value);
                    setAllocMap({});
                  }}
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
                <label>{allocatingPayment ? "Allocation Date" : "Payment Date"}</label>
                <input
                  type="date"
                  className="input"
                  value={paymentDate}
                  onChange={(e) => setPaymentDate(e.target.value)}
                  required
                />
              </div>
              <div className="field">
                <label>Total Amount (₹)</label>
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  className="input text-right"
                  disabled={!!allocatingPayment}
                  value={totalAmount}
                  onChange={(e) => setTotalAmount(e.target.value)}
                  required
                />
              </div>
            </div>

            {!allocatingPayment && (
              <>
                <div className="form-grid-3" style={{ marginBottom: 12 }}>
                  <div className="field">
                    <label>Payment Mode</label>
                    <select className="select" value={paymentMode} onChange={(e) => setPaymentMode(e.target.value)}>
                      <option value="CASH">Cash</option>
                      <option value="UPI">UPI</option>
                      <option value="BANK">Bank Transfer</option>
                      <option value="NEFT">NEFT</option>
                      <option value="RTGS">RTGS</option>
                      <option value="CHEQUE">Cheque</option>
                      <option value="OTHER">Other</option>
                    </select>
                  </div>
                  <div className="field">
                    <label>Reference / UTR / Cheque No.</label>
                    <input
                      className="input"
                      value={referenceNumber}
                      onChange={(e) => setReferenceNumber(e.target.value)}
                      placeholder="UTR or Cheque No."
                    />
                  </div>
                  <div className="field">
                    <label>Notes</label>
                    <input
                      className="input"
                      value={notes}
                      onChange={(e) => setNotes(e.target.value)}
                      placeholder="Payment / advance remark"
                    />
                  </div>
                </div>

                {paymentMode !== "CASH" && (
                  <div className="field" style={{ marginBottom: 12 }}>
                    <label>Bank Account (for Bank Book &amp; Reconciliation)</label>
                    <select
                      className="select"
                      value={bankAccountId}
                      onChange={(e) => setBankAccountId(e.target.value)}
                    >
                      <option value="">General Bank GL (1020) — No Specific Bank Subledger</option>
                      {bankAccounts.map((acc) => (
                        <option key={acc.id} value={acc.id}>
                          {acc.account_name}
                          {acc.bank_name ? ` — ${acc.bank_name}` : ""}
                          {acc.masked_account_number ? ` (${acc.masked_account_number})` : ""}
                        </option>
                      ))}
                    </select>
                  </div>
                )}
              </>
            )}

            <div style={{ marginBottom: 8, display: "flex", justifyContent: "space-between", fontSize: "0.82rem" }}>
              <strong>Allocate to Open Supplier Bills (leave blank to store as Advance):</strong>
              <span>
                Allocated: <strong>₹{formatPrice(allocatedSum)}</strong> · Advance:{" "}
                <strong style={{ color: "#15803D" }}>₹{formatPrice(advanceRemaining)}</strong>
              </span>
            </div>

            <div className="table-wrap" style={{ maxHeight: 230, overflowY: "auto" }}>
              {openBills.length === 0 ? (
                <div className="empty-state" style={{ padding: 18 }}>
                  No open bills for this supplier. Entire payment will be held as 1150 Supplier Advance.
                </div>
              ) : (
                <table className="erp-table">
                  <thead>
                    <tr>
                      <th>Bill No.</th>
                      <th>Bill Date / Due</th>
                      <th className="text-right">Grand Total</th>
                      <th className="text-right">Outstanding</th>
                      <th className="text-right" style={{ width: 135 }}>Allocate (₹)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {openBills.map((b) => (
                      <tr key={b.id}>
                        <td className="num"><strong>{b.bill_number}</strong></td>
                        <td>{b.bill_date}{b.due_date ? ` / ${b.due_date}` : ""}</td>
                        <td className="text-right num">{formatPrice(b.grand_total)}</td>
                        <td className="text-right num"><strong>{formatPrice(b.outstanding_amount)}</strong></td>
                        <td>
                          <input
                            type="number"
                            step="0.01"
                            min="0"
                            max={b.outstanding_amount}
                            className="input text-right"
                            value={allocMap[b.id] ?? ""}
                            placeholder="0.00"
                            onChange={(e) =>
                              setAllocMap((prev) => ({ ...prev, [b.id]: e.target.value }))
                            }
                          />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>

          <div className="modal-footer">
            <button type="button" className="btn btn-secondary" onClick={onClose} disabled={submitting}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? "Posting..." : allocatingPayment ? "Allocate Advance" : "Post Supplier Payment"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

