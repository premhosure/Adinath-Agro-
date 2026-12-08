import { useMemo, useState } from "react";
import { AlertCircle, Plus, Trash2, X } from "lucide-react";
import { apiRequest } from "../../api/client";
import { computeExpensePreview } from "../../utils/billingCalc";
import { formatCurrency, formatPrice } from "../../utils/formatters";

export default function ExpenseFormModal({
  expense = null,
  categories = [],
  bankAccounts = [],
  shopStateCode = "",
  canPost = false,
  canPay = false,
  onClose,
  onSaved,
}) {
  const activeCategories = useMemo(
    () => categories.filter((c) => c.is_active || c.id === expense?.category_id),
    [categories, expense?.category_id]
  );

  const [expenseDate, setExpenseDate] = useState(
    expense?.expense_date || new Date().toISOString().slice(0, 10)
  );
  const [categoryId, setCategoryId] = useState(
    expense?.category_id || activeCategories[0]?.id || ""
  );
  const [paidTo, setPaidTo] = useState(expense?.paid_to || "");
  const [description, setDescription] = useState(expense?.description || "");
  const [referenceNumber, setReferenceNumber] = useState(expense?.reference_number || "");
  const [supplyType, setSupplyType] = useState(expense?.supply_type || "INTRA_STATE");
  const [isItcEligible, setIsItcEligible] = useState(
    expense ? Boolean(expense.is_itc_eligible) : false
  );
  const [notes, setNotes] = useState(expense?.notes || "");
  const [attachmentName, setAttachmentName] = useState(expense?.attachment_name || "");
  const [attachmentMime, setAttachmentMime] = useState(expense?.attachment_mime || "");
  const [attachmentData, setAttachmentData] = useState(expense?.attachment_data || "");

  const [items, setItems] = useState(() => {
    if (expense?.items?.length) {
      return expense.items.map((it) => ({
        key: it.id || String(Math.random()),
        category_id: it.category_id,
        description: it.description,
        quantity: String(it.quantity),
        unit_price: String(Number(it.unit_price).toFixed(2)),
        discount_type: it.discount_type || "FIXED",
        discount_value: String(it.discount_value ?? "0.00"),
        gst_rate: String(it.gst_rate ?? "0.00"),
        is_itc_eligible: Boolean(it.is_itc_eligible),
      }));
    }
    return [
      {
        key: `ln-${Date.now()}`,
        category_id: activeCategories[0]?.id || "",
        description: "",
        quantity: "1",
        unit_price: "0.00",
        discount_type: "FIXED",
        discount_value: "0.00",
        gst_rate: "0.00",
        is_itc_eligible: false,
      },
    ];
  });

  const [payImmediately, setPayImmediately] = useState(false);
  const [payMode, setPayMode] = useState("CASH");
  const [payAmount, setPayAmount] = useState("");
  const [payBankId, setPayBankId] = useState(bankAccounts[0]?.id || "");
  const [payRef, setPayRef] = useState("");

  const [confirmPost, setConfirmPost] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const preview = useMemo(
    () =>
      computeExpensePreview({
        items,
        supplyType,
        headerIsItcEligible: isItcEligible,
      }),
    [items, supplyType, isItcEligible]
  );

  function handleAttachmentChange(e) {
    const file = e.target.files?.[0];
    if (!file) return;
    if (file.size > 2 * 1024 * 1024) {
      setError("Bill attachment file size must not exceed 2 MB.");
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      setAttachmentName(file.name);
      setAttachmentMime(file.type || "application/octet-stream");
      setAttachmentData(String(reader.result || ""));
    };
    reader.readAsDataURL(file);
  }

  function addLine() {
    setItems((prev) => [
      ...prev,
      {
        key: `ln-${Date.now()}-${prev.length}`,
        category_id: categoryId || activeCategories[0]?.id || "",
        description: "",
        quantity: "1",
        unit_price: "0.00",
        discount_type: "FIXED",
        discount_value: "0.00",
        gst_rate: "0.00",
        is_itc_eligible: isItcEligible,
      },
    ]);
  }

  function updateLine(idx, field, value) {
    setItems((prev) =>
      prev.map((row, i) => (i === idx ? { ...row, [field]: value } : row))
    );
  }

  function removeLine(idx) {
    if (items.length <= 1) return;
    setItems((prev) => prev.filter((_, i) => i !== idx));
  }

  async function saveExpense(postNow) {
    setError("");
    if (!categoryId) {
      setError("Select a primary expense category.");
      return;
    }
    if (!paidTo.trim()) {
      setError("Payee (Paid To) is required.");
      return;
    }
    if (!description.trim() || description.trim().length < 2) {
      setError("Expense description is required.");
      return;
    }
    if (items.some((it) => !it.description.trim() || Number(it.quantity || 0) <= 0)) {
      setError("All expense lines must have a description and positive quantity.");
      return;
    }
    if (preview.totalAmount <= 0) {
      setError("Expense total amount must be greater than zero.");
      return;
    }

    if (postNow && payImmediately) {
      const pAmt = Number(payAmount || 0);
      if (pAmt <= 0 || pAmt > preview.totalAmount + 0.001) {
        setError("Immediate payment amount must be positive and not exceed total expense.");
        return;
      }
    }

    setSaving(true);
    try {
      const linePayload = items.map((it) => ({
        category_id: it.category_id || categoryId,
        description: it.description.trim(),
        quantity: Number(it.quantity).toFixed(3),
        unit_price: Number(it.unit_price).toFixed(4),
        discount_type: it.discount_type,
        discount_value: Number(it.discount_value || 0).toFixed(2),
        gst_rate: Number(it.gst_rate || 0).toFixed(2),
        is_itc_eligible: Boolean(it.is_itc_eligible),
      }));

      const idemKey =
        typeof crypto !== "undefined" && crypto.randomUUID
          ? `exp-${crypto.randomUUID()}`
          : `exp-${Date.now()}`;

      let saved;
      if (expense) {
        saved = await apiRequest(`/api/expenses/${expense.id}`, {
          method: "PATCH",
          body: {
            expense_date: expenseDate,
            category_id: categoryId,
            paid_to: paidTo.trim(),
            description: description.trim(),
            reference_number: referenceNumber.trim() || null,
            attachment_name: attachmentName || null,
            attachment_mime: attachmentMime || null,
            attachment_data: attachmentData || null,
            supply_type: supplyType,
            is_itc_eligible: isItcEligible,
            notes: notes.trim() || null,
            items: linePayload,
          },
        });
        if (postNow) {
          saved = await apiRequest(`/api/expenses/${expense.id}/post`, {
            method: "POST",
            headers: { "Idempotency-Key": idemKey },
            body: {
              idempotency_key: idemKey,
              initial_payment: payImmediately
                ? {
                    payment_date: expenseDate,
                    payment_mode: payMode,
                    amount: Number(payAmount).toFixed(2),
                    bank_account_id: payMode !== "CASH" && payBankId ? payBankId : null,
                    reference_number: payRef.trim() || null,
                  }
                : null,
            },
          });
        }
      } else {
        saved = await apiRequest("/api/expenses", {
          method: "POST",
          headers: { "Idempotency-Key": idemKey },
          body: {
            expense_date: expenseDate,
            category_id: categoryId,
            paid_to: paidTo.trim(),
            description: description.trim(),
            reference_number: referenceNumber.trim() || null,
            attachment_name: attachmentName || null,
            attachment_mime: attachmentMime || null,
            attachment_data: attachmentData || null,
            supply_type: supplyType,
            is_itc_eligible: isItcEligible,
            notes: notes.trim() || null,
            post_immediately: postNow,
            idempotency_key: idemKey,
            initial_payment:
              postNow && payImmediately
                ? {
                    payment_date: expenseDate,
                    payment_mode: payMode,
                    amount: Number(payAmount).toFixed(2),
                    bank_account_id: payMode !== "CASH" && payBankId ? payBankId : null,
                    reference_number: payRef.trim() || null,
                  }
                : null,
            items: linePayload,
          },
        });
      }
      onSaved(saved);
    } catch (err) {
      setError(err.message || "Unable to save expense voucher.");
    } finally {
      setSaving(false);
      setConfirmPost(false);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 980 }}>
        <div className="modal-header">
          <h3>
            {expense ? `Edit Draft Expense — ${expense.expense_number}` : "Record Operating Expense"}
          </h3>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="modal-body" style={{ gap: 14 }}>
          {error && (
            <div className="alert alert-error">
              <AlertCircle size={16} />
              <span>{error}</span>
            </div>
          )}

          <div className="form-grid-3">
            <div className="field">
              <label>Expense Date *</label>
              <input
                type="date"
                className="input"
                value={expenseDate}
                onChange={(e) => setExpenseDate(e.target.value)}
                required
              />
            </div>
            <div className="field">
              <label>Primary Category *</label>
              <select
                className="select"
                value={categoryId}
                onChange={(e) => {
                  const newCat = e.target.value;
                  setCategoryId(newCat);
                  setItems((prev) =>
                    prev.map((row) => ({ ...row, category_id: newCat }))
                  );
                }}
              >
                {activeCategories.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name} ({c.account_code})
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>Paid To (Vendor / Payee) *</label>
              <input
                className="input"
                placeholder="e.g. HESCOM / Ravi Transport"
                value={paidTo}
                onChange={(e) => setPaidTo(e.target.value)}
                required
              />
            </div>
          </div>

          <div className="form-grid-3">
            <div className="field">
              <label>Description / Summary *</label>
              <input
                className="input"
                placeholder="e.g. Monthly shop electricity bill"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                required
              />
            </div>
            <div className="field">
              <label>Bill / Reference No.</label>
              <input
                className="input"
                placeholder="Optional supplier bill or voucher ref"
                value={referenceNumber}
                onChange={(e) => setReferenceNumber(e.target.value)}
              />
            </div>
            <div className="field">
              <label>GST Supply Type{shopStateCode ? ` (Store ${shopStateCode})` : ""}</label>
              <select
                className="select"
                value={supplyType}
                onChange={(e) => setSupplyType(e.target.value)}
              >
                <option value="INTRA_STATE">Intra-State (CGST + SGST)</option>
                <option value="INTER_STATE">Inter-State (IGST)</option>
              </select>
            </div>
          </div>

          <div className="form-grid-2" style={{ alignItems: "center" }}>
            <label className="checkbox-label">
              <input
                type="checkbox"
                checked={isItcEligible}
                onChange={(e) => {
                  const chk = e.target.checked;
                  setIsItcEligible(chk);
                  setItems((prev) => prev.map((r) => ({ ...r, is_itc_eligible: chk })));
                }}
              />
              <span>
                Eligible for GST Input Tax Credit (ITC) —{" "}
                <span style={{ color: "var(--text-muted)", fontWeight: 400 }}>
                  leave unchecked for ineligible/non-GST bills
                </span>
              </span>
            </label>
            <div className="field">
              <label>Optional Bill Attachment (Image / PDF, max 2 MB)</label>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <input
                  type="file"
                  accept="image/*,.pdf"
                  onChange={handleAttachmentChange}
                  style={{ fontSize: "0.78rem" }}
                />
                {attachmentName && (
                  <span style={{ fontSize: "0.75rem", color: "var(--navy)" }}>
                    {attachmentName}
                  </span>
                )}
              </div>
            </div>
          </div>

          <div>
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                marginBottom: 8,
              }}
            >
              <strong style={{ fontSize: "0.88rem" }}>Expense Line Items</strong>
              <button type="button" className="btn btn-secondary btn-sm" onClick={addLine}>
                <Plus size={14} /> Add Line
              </button>
            </div>

            <div className="table-wrap" style={{ border: "1px solid var(--border-subtle)", borderRadius: 6 }}>
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>Category</th>
                    <th>Line Description *</th>
                    <th style={{ width: 76 }}>Qty</th>
                    <th style={{ width: 98 }}>Rate (₹)</th>
                    <th style={{ width: 88 }}>Disc Type</th>
                    <th style={{ width: 82 }}>Disc Val</th>
                    <th style={{ width: 74 }}>GST %</th>
                    <th style={{ width: 42 }}>ITC</th>
                    <th className="text-right">Total (₹)</th>
                    <th style={{ width: 42 }}></th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((ln, idx) => {
                    const prevLine = preview.lines[idx];
                    return (
                      <tr key={ln.key}>
                        <td style={{ minWidth: 120 }}>
                          <select
                            className="select"
                            value={ln.category_id}
                            onChange={(e) => updateLine(idx, "category_id", e.target.value)}
                          >
                            {activeCategories.map((c) => (
                              <option key={c.id} value={c.id}>
                                {c.name}
                              </option>
                            ))}
                          </select>
                        </td>
                        <td style={{ minWidth: 160 }}>
                          <input
                            className="input"
                            placeholder="Item / charge detail"
                            value={ln.description}
                            onChange={(e) => updateLine(idx, "description", e.target.value)}
                            required
                          />
                        </td>
                        <td>
                          <input
                            type="number"
                            step="0.001"
                            min="0.001"
                            className="input num"
                            style={{ padding: "4px 6px", textAlign: "right" }}
                            value={ln.quantity}
                            onChange={(e) => updateLine(idx, "quantity", e.target.value)}
                          />
                        </td>
                        <td>
                          <input
                            type="number"
                            step="0.01"
                            min="0"
                            className="input num"
                            style={{ padding: "4px 6px", textAlign: "right" }}
                            value={ln.unit_price}
                            onChange={(e) => updateLine(idx, "unit_price", e.target.value)}
                          />
                        </td>
                        <td>
                          <select
                            className="select"
                            value={ln.discount_type}
                            onChange={(e) => updateLine(idx, "discount_type", e.target.value)}
                          >
                            <option value="FIXED">₹</option>
                            <option value="PERCENT">%</option>
                          </select>
                        </td>
                        <td>
                          <input
                            type="number"
                            step="0.01"
                            min="0"
                            className="input num"
                            style={{ padding: "4px 6px", textAlign: "right" }}
                            value={ln.discount_value}
                            onChange={(e) => updateLine(idx, "discount_value", e.target.value)}
                          />
                        </td>
                        <td>
                          <input
                            type="number"
                            step="0.01"
                            min="0"
                            max="100"
                            className="input num"
                            style={{ padding: "4px 6px", textAlign: "right" }}
                            value={ln.gst_rate}
                            onChange={(e) => updateLine(idx, "gst_rate", e.target.value)}
                          />
                        </td>
                        <td style={{ textAlign: "center" }}>
                          <input
                            type="checkbox"
                            checked={Boolean(ln.is_itc_eligible)}
                            onChange={(e) => updateLine(idx, "is_itc_eligible", e.target.checked)}
                          />
                        </td>
                        <td className="text-right num">
                          <strong>{formatPrice(prevLine?.total_amount || 0)}</strong>
                        </td>
                        <td>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => removeLine(idx)}
                            disabled={items.length <= 1}
                            title="Remove line"
                          >
                            <Trash2 size={13} />
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          <div className="card" style={{ padding: 14, background: "var(--bg-subtle)", gap: 8 }}>
            <div className="form-grid-3">
              <div>
                <div className="kpi-label">Taxable Amount</div>
                <div className="num" style={{ fontWeight: 600 }}>
                  {formatCurrency(preview.taxableAmount)} (Disc: {formatCurrency(preview.discountTotal)})
                </div>
              </div>
              <div>
                <div className="kpi-label">GST Breakdown</div>
                <div className="num" style={{ fontWeight: 600 }}>
                  {formatCurrency(preview.gstAmount)} (ITC: {formatCurrency(preview.itcEligibleGst)} |
                  Non-ITC: {formatCurrency(preview.nonItcGst)})
                </div>
              </div>
              <div>
                <div className="kpi-label">Total Expense Amount</div>
                <div className="num" style={{ fontWeight: 700, fontSize: "1.08rem", color: "var(--navy)" }}>
                  {formatCurrency(preview.totalAmount)}
                </div>
              </div>
            </div>
            <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
              {preview.amountInWords}
            </div>
          </div>

          {canPost && canPay && (
            <div className="card" style={{ padding: 12, gap: 10 }}>
              <label className="checkbox-label" style={{ fontWeight: 600 }}>
                <input
                  type="checkbox"
                  checked={payImmediately}
                  onChange={(e) => {
                    const chk = e.target.checked;
                    setPayImmediately(chk);
                    if (chk && !payAmount) {
                      setPayAmount(preview.totalAmount.toFixed(2));
                    }
                  }}
                />
                <span>Record Payment Immediately on Post (Cash / UPI / Bank)</span>
              </label>

              {payImmediately && (
                <div className="form-grid-3">
                  <div className="field">
                    <label>Payment Mode</label>
                    <select
                      className="select"
                      value={payMode}
                      onChange={(e) => setPayMode(e.target.value)}
                    >
                      <option value="CASH">Cash</option>
                      <option value="UPI">UPI</option>
                      <option value="BANK">Bank Transfer</option>
                      <option value="CHEQUE">Cheque</option>
                      <option value="OTHER">Other</option>
                    </select>
                  </div>
                  <div className="field">
                    <label>Amount Paid (₹)</label>
                    <input
                      type="number"
                      step="0.01"
                      min="0.01"
                      className="input num"
                      value={payAmount}
                      onChange={(e) => setPayAmount(e.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label>Reference No.</label>
                    <input
                      className="input"
                      placeholder="UTR / Cheque / Voucher ref"
                      value={payRef}
                      onChange={(e) => setPayRef(e.target.value)}
                    />
                  </div>
                </div>
              )}

              {payImmediately && payMode !== "CASH" && (
                <div className="field">
                  <label>Paid From Bank Account (Optional)</label>
                  <select
                    className="select"
                    value={payBankId}
                    onChange={(e) => setPayBankId(e.target.value)}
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
            </div>
          )}

          <div className="field">
            <label>Notes</label>
            <input
              className="input"
              placeholder="Optional internal audit remarks"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
            />
          </div>

          {confirmPost && (
            <div className="alert" style={{ background: "#eff6ff", border: "1px solid #93c5fd", color: "#1e3a8a" }}>
              <span>
                Confirm posting expense voucher for{" "}
                <strong>{formatCurrency(preview.totalAmount)}</strong>? Posted expenses are immutable in the general ledger.
              </span>
              <div style={{ display: "flex", gap: 8 }}>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => setConfirmPost(false)}
                  disabled={saving}
                >
                  Back
                </button>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={() => saveExpense(true)}
                  disabled={saving}
                >
                  {saving ? "Posting..." : "Confirm & Post Expense"}
                </button>
              </div>
            </div>
          )}
        </div>

        <div className="modal-footer">
          <button type="button" className="btn btn-secondary" onClick={onClose} disabled={saving}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => saveExpense(false)}
            disabled={saving}
          >
            Save Draft
          </button>
          {canPost && (
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => setConfirmPost(true)}
              disabled={saving}
            >
              Post Expense
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
