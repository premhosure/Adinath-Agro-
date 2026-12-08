import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertCircle, Search, X } from "lucide-react";
import { apiRequest } from "../../api/client";
import { computeSalesReturnPreview } from "../../utils/billingCalc";
import { formatCurrency, formatPrice, formatQuantity } from "../../utils/formatters";

export default function SalesReturnModal({
  initialInvoiceId = null,
  canPostReturn = false,
  onClose,
  onSaved,
}) {
  const [invSearch, setInvSearch] = useState("");
  const [invoiceOptions, setInvoiceOptions] = useState([]);
  const [selectedInvoiceId, setSelectedInvoiceId] = useState(initialInvoiceId || "");
  const [eligibility, setEligibility] = useState(null);
  const [loadingEligibility, setLoadingEligibility] = useState(false);

  const [returnDate, setReturnDate] = useState(new Date().toISOString().slice(0, 10));
  const [reason, setReason] = useState("");
  const [notes, setNotes] = useState("");
  const [lineStates, setLineStates] = useState([]);

  const [saving, setSaving] = useState(false);
  const [confirmPost, setConfirmPost] = useState(false);
  const [error, setError] = useState("");

  const searchInvoices = useCallback(async (q = "") => {
    try {
      const data = await apiRequest("/api/billing/invoices", {
        params: {
          q: q.trim() || undefined,
          financial_status: "POSTED",
          page: 1,
          page_size: 40,
        },
      });
      setInvoiceOptions(data.items || []);
    } catch {
      // Errors surfaced when loading eligibility
    }
  }, []);

  useEffect(() => {
    searchInvoices("");
  }, [searchInvoices]);

  useEffect(() => {
    if (!selectedInvoiceId) {
      setEligibility(null);
      setLineStates([]);
      return;
    }
    let active = true;
    (async () => {
      setLoadingEligibility(true);
      setError("");
      try {
        const data = await apiRequest(
          `/api/billing/returns/eligible-invoices/${selectedInvoiceId}`
        );
        if (!active) return;
        setEligibility(data);
        setLineStates(
          (data.lines || []).map((ln) => {
            const firstNonExpired = (ln.delivered_batches || []).find(
              (b) => !b.is_expired && Number(b.eligible_base_qty) > 0
            );
            const fallbackBatch = (ln.delivered_batches || []).find(
              (b) => Number(b.eligible_base_qty) > 0
            );
            const picked = firstNonExpired || fallbackBatch || null;
            const maxBase = picked ? Number(picked.eligible_base_qty) : Number(ln.eligible_base_qty);
            const defaultDisp = picked?.is_expired ? "QUARANTINE" : "RESTOCK";
            return {
              ...ln,
              selected: false,
              return_qty: maxBase > 0 ? String(Number((maxBase / Number(ln.uom_factor || 1)).toFixed(3))) : "0",
              batch_id: picked?.batch_id || "",
              disposition: defaultDisp,
              max_base_qty: maxBase,
            };
          })
        );
      } catch (err) {
        if (!active) return;
        setError(err.message || "Failed to load invoice return eligibility.");
        setEligibility(null);
        setLineStates([]);
      } finally {
        if (active) setLoadingEligibility(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [selectedInvoiceId]);

  const selectedLines = useMemo(
    () => lineStates.filter((ln) => ln.selected && Number(ln.return_qty || 0) > 0),
    [lineStates]
  );

  const preview = useMemo(() => computeSalesReturnPreview(selectedLines), [selectedLines]);

  function updateLine(idx, patch) {
    setLineStates((prev) =>
      prev.map((row, i) => {
        if (i !== idx) return row;
        const next = { ...row, ...patch };
        if (patch.batch_id !== undefined && row.delivered_batches?.length) {
          const b = row.delivered_batches.find((x) => String(x.batch_id) === String(patch.batch_id));
          next.max_base_qty = b ? Number(b.eligible_base_qty) : Number(row.eligible_base_qty);
          if (b?.is_expired && next.disposition === "RESTOCK") {
            next.disposition = "QUARANTINE";
          }
        }
        return next;
      })
    );
  }

  async function submitReturn(postImmediately) {
    setError("");
    if (!selectedInvoiceId) {
      setError("Select a posted invoice first.");
      return;
    }
    if (!reason.trim() || reason.trim().length < 2) {
      setError("Please enter a valid return reason.");
      return;
    }
    if (!selectedLines.length) {
      setError("Select at least one delivered item with a positive return quantity.");
      return;
    }

    for (const ln of selectedLines) {
      const baseQty = Number(ln.return_qty || 0) * Number(ln.uom_factor || 1);
      if (baseQty > Number(ln.max_base_qty || 0) + 0.0001) {
        setError(
          `Return qty for ${ln.product_name} exceeds eligible delivered qty (${formatQuantity(
            ln.max_base_qty
          )} ${ln.base_uom}).`
        );
        return;
      }
      if (ln.track_batch && !ln.batch_id) {
        setError(`Batch selection is required for ${ln.product_name}.`);
        return;
      }
      const bInfo = (ln.delivered_batches || []).find((b) => String(b.batch_id) === String(ln.batch_id));
      if (bInfo?.is_expired && ln.disposition === "RESTOCK") {
        setError(
          `Batch ${bInfo.batch_number} is expired and cannot be set to RESTOCK. Choose QUARANTINE, DAMAGED, or DISPOSED.`
        );
        return;
      }
    }

    setSaving(true);
    try {
      const idemKey =
        typeof crypto !== "undefined" && crypto.randomUUID
          ? `sr-${crypto.randomUUID()}`
          : `sr-${Date.now()}`;
      const created = await apiRequest("/api/billing/returns", {
        method: "POST",
        headers: { "Idempotency-Key": idemKey },
        body: {
          invoice_id: selectedInvoiceId,
          return_date: returnDate,
          reason: reason.trim(),
          notes: notes.trim() || null,
          post_immediately: postImmediately,
          idempotency_key: idemKey,
          items: selectedLines.map((ln) => ({
            invoice_item_id: ln.invoice_item_id,
            entered_uom: ln.entered_uom,
            return_qty: Number(ln.return_qty).toFixed(3),
            batch_id: ln.batch_id || null,
            disposition: ln.disposition,
          })),
        },
      });
      onSaved(created);
    } catch (err) {
      setError(err.message || "Unable to create sales return.");
    } finally {
      setSaving(false);
      setConfirmPost(false);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 960 }}>
        <div className="modal-header">
          <h3>Create Sales Return &amp; Credit Note</h3>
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

          <div className="form-grid-3" style={{ alignItems: "end" }}>
            <div className="field">
              <label>Search Posted Invoice</label>
              <div className="input-icon-wrap">
                <Search size={14} className="input-icon-left" />
                <input
                  className="input input-with-icon"
                  placeholder="Invoice no., customer..."
                  value={invSearch}
                  onChange={(e) => {
                    setInvSearch(e.target.value);
                    searchInvoices(e.target.value);
                  }}
                />
              </div>
            </div>
            <div className="field">
              <label>Original Posted Invoice *</label>
              <select
                className="select"
                value={selectedInvoiceId}
                onChange={(e) => setSelectedInvoiceId(e.target.value)}
              >
                <option value="">Select posted invoice...</option>
                {invoiceOptions.map((inv) => (
                  <option key={inv.id} value={inv.id}>
                    {inv.invoice_number} — {inv.customer_name_snapshot} (
                    {formatCurrency(inv.grand_total)})
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>Return Date *</label>
              <input
                type="date"
                className="input"
                value={returnDate}
                onChange={(e) => setReturnDate(e.target.value)}
              />
            </div>
          </div>

          {eligibility && (
            <div
              className="card"
              style={{
                padding: "10px 14px",
                background: "var(--bg-subtle)",
                display: "flex",
                flexWrap: "wrap",
                gap: 16,
                fontSize: "0.82rem",
              }}
            >
              <span>
                Invoice: <strong>{eligibility.invoice_number}</strong> ({eligibility.invoice_date})
              </span>
              <span>
                Customer: <strong>{eligibility.customer_name}</strong>
              </span>
              <span>
                Supply: <strong>{eligibility.supply_type}</strong>
              </span>
              <span>
                Grand Total: <strong className="num">{formatCurrency(eligibility.grand_total)}</strong>
              </span>
              <span>
                Open Invoice Balance:{" "}
                <strong className="num">{formatCurrency(eligibility.outstanding_amount)}</strong>
              </span>
            </div>
          )}

          {loadingEligibility ? (
            <div className="empty-state">Checking delivered quantities and batches...</div>
          ) : eligibility ? (
            <div className="table-wrap" style={{ border: "1px solid var(--border-subtle)", borderRadius: 6 }}>
              <table className="erp-table">
                <thead>
                  <tr>
                    <th style={{ width: 34 }}>Sel</th>
                    <th>Product</th>
                    <th className="text-right">Delivered</th>
                    <th className="text-right">Eligible ({lineStates[0]?.base_uom || "base"})</th>
                    <th className="text-right">Rate (₹)</th>
                    <th className="text-right">GST</th>
                    <th>Batch</th>
                    <th style={{ width: 96 }}>Return Qty</th>
                    <th>Disposition</th>
                    <th className="text-right">Return Val (₹)</th>
                  </tr>
                </thead>
                <tbody>
                  {lineStates.map((ln, idx) => {
                    const prevLine = preview.lines.find((p) => p.invoice_item_id === ln.invoice_item_id);
                    const disabledLine = Number(ln.eligible_base_qty) <= 0;
                    return (
                      <tr key={ln.invoice_item_id}>
                        <td>
                          <input
                            type="checkbox"
                            disabled={disabledLine}
                            checked={ln.selected}
                            onChange={(e) => updateLine(idx, { selected: e.target.checked })}
                          />
                        </td>
                        <td>
                          <div style={{ fontWeight: 500 }}>{ln.product_name}</div>
                          <div style={{ fontSize: "0.73rem", color: "var(--text-muted)" }}>
                            {ln.product_sku} · {ln.entered_uom}
                          </div>
                        </td>
                        <td className="text-right num">
                          {formatQuantity(ln.delivered_base_qty)} {ln.base_uom}
                        </td>
                        <td className="text-right num">
                          <strong>{formatQuantity(ln.eligible_base_qty)}</strong>
                        </td>
                        <td className="text-right num">{formatPrice(ln.unit_price)}</td>
                        <td className="text-right num">{ln.gst_rate}%</td>
                        <td style={{ minWidth: 150 }}>
                          {ln.delivered_batches?.length ? (
                            <select
                              className="select"
                              disabled={disabledLine}
                              value={ln.batch_id}
                              onChange={(e) => updateLine(idx, { batch_id: e.target.value })}
                            >
                              {ln.delivered_batches.map((b) => (
                                <option key={b.batch_id || "none"} value={b.batch_id || ""}>
                                  {b.batch_number || "No Batch"} (Elig:{" "}
                                  {formatQuantity(b.eligible_base_qty)})
                                  {b.is_expired ? " [EXPIRED]" : ""}
                                </option>
                              ))}
                            </select>
                          ) : (
                            <span style={{ color: "var(--text-muted)", fontSize: "0.78rem" }}>—</span>
                          )}
                        </td>
                        <td>
                          <input
                            type="number"
                            step="0.001"
                            min="0.001"
                            disabled={disabledLine}
                            className="input num"
                            style={{ padding: "4px 6px", textAlign: "right" }}
                            value={ln.return_qty}
                            onChange={(e) =>
                              updateLine(idx, {
                                return_qty: e.target.value,
                                selected: Number(e.target.value || 0) > 0,
                              })
                            }
                          />
                        </td>
                        <td style={{ minWidth: 130 }}>
                          <select
                            className="select"
                            disabled={disabledLine}
                            value={ln.disposition}
                            onChange={(e) => updateLine(idx, { disposition: e.target.value })}
                          >
                            <option value="RESTOCK">RESTOCK</option>
                            <option value="QUARANTINE">QUARANTINE</option>
                            <option value="DAMAGED">DAMAGED</option>
                            <option value="DISPOSED">DISPOSED</option>
                          </select>
                        </td>
                        <td className="text-right num">
                          <strong>{formatPrice(prevLine?.computed_total || 0)}</strong>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="empty-state">Search and choose a posted invoice above to view eligible lines.</div>
          )}

          <div className="form-grid-2">
            <div className="field">
              <label>Return Reason *</label>
              <input
                className="input"
                placeholder="e.g. Unopened bags returned after sowing / Damaged in transit"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                required
              />
            </div>
            <div className="field">
              <label>Notes</label>
              <input
                className="input"
                placeholder="Optional inspection or credit note remark"
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
              />
            </div>
          </div>

          <div className="card" style={{ padding: 14, background: "var(--bg-subtle)", gap: 6 }}>
            <div className="form-grid-3">
              <div>
                <div className="kpi-label">Taxable Reversal</div>
                <div className="num" style={{ fontWeight: 600 }}>
                  {formatCurrency(preview.subtotalTaxable)}
                </div>
              </div>
              <div>
                <div className="kpi-label">
                  Output GST Reversal (
                  {eligibility?.supply_type === "INTER_STATE" ? "IGST" : "CGST + SGST"})
                </div>
                <div className="num" style={{ fontWeight: 600 }}>
                  {formatCurrency(preview.taxTotal)}
                </div>
              </div>
              <div>
                <div className="kpi-label">Total Credit Note / Return Value</div>
                <div className="num" style={{ fontWeight: 700, color: "var(--navy)", fontSize: "1.05rem" }}>
                  {formatCurrency(preview.grandTotal)}
                </div>
              </div>
            </div>
            <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
              {preview.amountInWords} (Original invoice prices, discounts, and GST snapshots preserved; resalable items restore inventory at original issue cost).
            </div>
          </div>

          {confirmPost && (
            <div className="alert" style={{ background: "#eff6ff", border: "1px solid #93c5fd", color: "#1e3a8a" }}>
              <span>
                Confirm posting Credit Note &amp; Sales Return for{" "}
                <strong>{formatCurrency(preview.grandTotal)}</strong>? Posted returns and stock movements are immutable.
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
                  onClick={() => submitReturn(true)}
                  disabled={saving}
                >
                  {saving ? "Posting..." : "Confirm & Post Return"}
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
            onClick={() => submitReturn(false)}
            disabled={saving || !selectedLines.length}
          >
            Save Draft Return
          </button>
          {canPostReturn && (
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => setConfirmPost(true)}
              disabled={saving || !selectedLines.length}
            >
              Post Return &amp; Credit Note
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
