import { useCallback, useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Loader2, Plus, Search, ShieldCheck, X } from "lucide-react";
import { apiRequest } from "../../api/client";
import { useAuth } from "../../context/AuthContext";
import { formatPrice, formatQuantity } from "../../utils/formatters";

const STATUS_BADGES = {
  PENDING_APPROVAL: "badge-warn",
  APPROVED: "badge-success",
  REJECTED: "badge-danger",
  CANCELLED: "badge-neutral",
};

export default function StockAdjustmentTab({
  products,
  onAdjusted,
  preselectedRequest = null,
  onClearPreselect = null,
}) {
  const { user } = useAuth();
  const activeGoods = (products || []).filter((p) => p.is_active && p.item_type === "goods");

  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [statusFilter, setStatusFilter] = useState("all");
  const [typeFilter, setTypeFilter] = useState("all");
  const [searchInput, setSearchInput] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");

  // New request modal state
  const [modalOpen, setModalOpen] = useState(false);
  const [productId, setProductId] = useState("");
  const [productBatches, setProductBatches] = useState([]);
  const [adjustmentType, setAdjustmentType] = useState("ADJUSTMENT_IN");
  const [enteredQty, setEnteredQty] = useState("");
  const [enteredUom, setEnteredUom] = useState("");
  const [unitCost, setUnitCost] = useState("");
  const [effectiveDate, setEffectiveDate] = useState(new Date().toISOString().slice(0, 10));
  const [batchId, setBatchId] = useState("");
  const [newBatchNumber, setNewBatchNumber] = useState("");
  const [newExpiryDate, setNewExpiryDate] = useState("");
  const [reason, setReason] = useState("");
  const [notes, setNotes] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [modalError, setModalError] = useState("");

  // Review dialog state
  const [reviewAction, setReviewAction] = useState(null); // { mode: 'approve'|'reject'|'cancel', row }
  const [reviewNote, setReviewNote] = useState("");
  const [reviewBusy, setReviewBusy] = useState(false);

  const loadAdjustments = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await apiRequest("/api/inventory/adjustments", {
        params: {
          status: statusFilter,
          adjustment_type: typeFilter,
          search: appliedSearch || undefined,
          page,
          page_size: 15,
        },
      });
      setItems(res.items || []);
      setTotal(res.total || 0);
    } catch (err) {
      setError(err?.message || "Failed to load stock adjustments.");
    } finally {
      setLoading(false);
    }
  }, [statusFilter, typeFilter, appliedSearch, page]);

  useEffect(() => {
    loadAdjustments();
  }, [loadAdjustments]);

  const selectedProduct = activeGoods.find((p) => p.id === productId) || null;

  useEffect(() => {
    if (!modalOpen || !productId) {
      setProductBatches([]);
      return;
    }
    apiRequest(`/api/inventory/products/${productId}/batches`)
      .then((b) => setProductBatches(b || []))
      .catch(() => setProductBatches([]));
  }, [modalOpen, productId]);

  useEffect(() => {
    if (!preselectedRequest) return;
    setModalError("");
    setProductId(preselectedRequest.product_id || activeGoods[0]?.id || "");
    setAdjustmentType(preselectedRequest.adjustment_type || "ADJUSTMENT_OUT");
    setEnteredQty(String(preselectedRequest.entered_qty || ""));
    setEnteredUom(preselectedRequest.entered_uom || "");
    setBatchId(preselectedRequest.batch_id || "");
    setNewBatchNumber("");
    setNewExpiryDate("");
    setUnitCost("");
    setEffectiveDate(new Date().toISOString().slice(0, 10));
    setReason(preselectedRequest.reason || "");
    setNotes("");
    setModalOpen(true);
    if (onClearPreselect) onClearPreselect();
  }, [preselectedRequest]); // eslint-disable-line react-hooks/exhaustive-deps

  function openNewModal() {
    const defProd = activeGoods[0] || null;
    setModalError("");
    setProductId(defProd?.id || "");
    setAdjustmentType("ADJUSTMENT_IN");
    setEnteredQty("");
    setEnteredUom(defProd?.base_uom || "");
    setUnitCost(defProd ? String(defProd.default_purchase_price || "0.00") : "0.00");
    setEffectiveDate(new Date().toISOString().slice(0, 10));
    setBatchId("");
    setNewBatchNumber("");
    setNewExpiryDate("");
    setReason("");
    setNotes("");
    setModalOpen(true);
  }

  function handleProductChange(nextId) {
    setProductId(nextId);
    setBatchId("");
    const prod = activeGoods.find((p) => p.id === nextId);
    if (prod) {
      setEnteredUom(prod.base_uom);
      setUnitCost(String(Number(prod.weighted_avg_cost || 0) > 0 ? prod.weighted_avg_cost : prod.default_purchase_price || "0.00"));
    }
  }

  async function handleCreateRequest(e) {
    e.preventDefault();
    if (!productId) {
      setModalError("Select a product.");
      return;
    }
    if (!enteredQty || Number(enteredQty) <= 0) {
      setModalError("Adjustment quantity must be greater than 0.");
      return;
    }
    if (!reason.trim() || reason.trim().length < 3) {
      setModalError("Mandatory reason (at least 3 characters) is required.");
      return;
    }
    setModalError("");
    setSubmitting(true);
    try {
      const created = await apiRequest("/api/inventory/adjustments", {
        method: "POST",
        body: {
          product_id: productId,
          adjustment_type: adjustmentType,
          entered_qty: String(Number(enteredQty)),
          entered_uom: enteredUom || selectedProduct?.base_uom || null,
          unit_cost: adjustmentType === "ADJUSTMENT_IN" && unitCost !== "" ? String(Number(unitCost)) : null,
          effective_date: effectiveDate,
          batch_id: batchId || null,
          new_batch_number: !batchId && newBatchNumber.trim() ? newBatchNumber.trim() : null,
          new_expiry_date: !batchId && newExpiryDate ? newExpiryDate : null,
          reason: reason.trim(),
          notes: notes.trim() || null,
        },
      });
      setModalOpen(false);
      setSuccessMsg(`Created pending adjustment ${created.adjustment_number}. A second user must approve it before stock updates.`);
      await loadAdjustments();
      if (onAdjusted) await onAdjusted();
    } catch (err) {
      setModalError(err?.message || "Failed to submit stock adjustment.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleConfirmReview() {
    if (!reviewAction) return;
    setReviewBusy(true);
    setError("");
    try {
      const { mode, row } = reviewAction;
      const updated = await apiRequest(`/api/inventory/adjustments/${row.id}/${mode}`, {
        method: "POST",
        body: { note: reviewNote.trim() || null },
      });
      setReviewAction(null);
      setReviewNote("");
      setSuccessMsg(
        mode === "approve"
          ? `Approved ${updated.adjustment_number}; stock balance, movement ledger, and GL updated.`
          : mode === "reject"
            ? `Rejected ${updated.adjustment_number}.`
            : `Cancelled ${updated.adjustment_number}.`
      );
      await loadAdjustments();
      if (onAdjusted) await onAdjusted();
    } catch (err) {
      setError(err?.message || "Action failed.");
      setReviewAction(null);
    } finally {
      setReviewBusy(false);
    }
  }

  const uomOptions = selectedProduct
    ? Array.from(
        new Set(
          [
            selectedProduct.base_uom,
            selectedProduct.purchase_uom,
            selectedProduct.sales_uom,
            ...(selectedProduct.uom_conversions || []).map((c) => c.uom_name),
          ].filter(Boolean)
        )
      )
    : [];

  const totalPages = Math.max(1, Math.ceil(total / 15));

  return (
    <div style={{ display: "grid", gap: 14 }}>
      <div
        style={{
          fontSize: "0.82rem",
          background: "#F8FAFC",
          border: "1px solid var(--border-subtle)",
          borderRadius: "var(--radius-sm)",
          padding: "10px 14px",
          display: "flex",
          flexWrap: "wrap",
          justifyContent: "space-between",
          gap: 10,
          alignItems: "center",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <ShieldCheck size={16} color="#123B63" />
          <span>
            <strong>Two-Person Approval Policy:</strong> Stock adjustments stay pending until a second authorized reviewer approves them. Creators cannot approve their own adjustments.
          </span>
        </div>
        <button type="button" className="btn btn-primary btn-sm" onClick={openNewModal} disabled={activeGoods.length === 0}>
          <Plus size={14} />
          New Stock Adjustment
        </button>
      </div>

      {error && (
        <div className="alert alert-error">
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      {successMsg && (
        <div
          style={{
            background: "#ECFDF5",
            border: "1px solid #A7F3D0",
            color: "#065F46",
            padding: "9px 12px",
            borderRadius: "var(--radius-sm)",
            display: "flex",
            alignItems: "center",
            gap: 8,
            fontSize: "0.86rem",
          }}
        >
          <CheckCircle2 size={16} />
          <span>{successMsg}</span>
        </div>
      )}

      <div className="filter-bar">
        <div className="filter-search">
          <div className="input-icon-wrap">
            <Search size={15} className="input-icon-left" />
            <input
              type="search"
              className="input input-with-icon"
              placeholder="Search adjustment no., SKU, product, or reason..."
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
            />
          </div>
        </div>

        <select
          className="select filter-select"
          value={statusFilter}
          onChange={(e) => {
            setStatusFilter(e.target.value);
            setPage(1);
          }}
        >
          <option value="all">All Statuses</option>
          <option value="PENDING_APPROVAL">Pending Approval</option>
          <option value="APPROVED">Approved</option>
          <option value="REJECTED">Rejected</option>
          <option value="CANCELLED">Cancelled</option>
        </select>

        <select
          className="select filter-select"
          value={typeFilter}
          onChange={(e) => {
            setTypeFilter(e.target.value);
            setPage(1);
          }}
        >
          <option value="all">Add &amp; Reduce</option>
          <option value="ADJUSTMENT_IN">Add Stock (+)</option>
          <option value="ADJUSTMENT_OUT">Reduce Stock (-)</option>
        </select>

        <button
          type="button"
          className="btn btn-primary"
          onClick={() => {
            setAppliedSearch(searchInput.trim());
            setPage(1);
          }}
        >
          Search
        </button>
      </div>

      <div className="card">
        <div className="table-wrap">
          {loading ? (
            <div className="empty-state">
              <span className="loading-inline">
                <Loader2 size={16} className="spin" />
                Loading stock adjustments...
              </span>
            </div>
          ) : items.length === 0 ? (
            <div className="empty-state">No stock adjustment requests found for the active filters.</div>
          ) : (
            <table className="erp-table">
              <thead>
                <tr>
                  <th>Adj. No.</th>
                  <th>Date</th>
                  <th>Product &amp; Batch</th>
                  <th>Type</th>
                  <th className="text-right">Qty</th>
                  <th className="text-right">Unit Cost (₹)</th>
                  <th>Reason &amp; Audit</th>
                  <th>Status</th>
                  <th className="text-center">Actions</th>
                </tr>
              </thead>
              <tbody>
                {items.map((row) => {
                  const isSelf = user?.id && row.requested_by_user_id === user.id;
                  return (
                    <tr key={row.id}>
                      <td className="num" style={{ fontWeight: 600, whiteSpace: "nowrap" }}>
                        {row.adjustment_number}
                      </td>
                      <td className="num" style={{ whiteSpace: "nowrap" }}>{row.effective_date}</td>
                      <td>
                        <div style={{ fontWeight: 600 }}>{row.product_name}</div>
                        <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                          {row.product_sku}
                          {row.batch_number ? ` · Batch ${row.batch_number}` : ""}
                        </div>
                      </td>
                      <td>
                        <span className={`badge ${row.adjustment_type === "ADJUSTMENT_IN" ? "badge-success" : "badge-warn"}`}>
                          {row.adjustment_type === "ADJUSTMENT_IN" ? "ADD (+)" : "REDUCE (-)"}
                        </span>
                      </td>
                      <td className="text-right num" style={{ fontWeight: 600 }}>
                        {row.adjustment_type === "ADJUSTMENT_IN" ? "+" : "-"}
                        {formatQuantity(row.base_quantity)} {row.base_uom}
                      </td>
                      <td className="text-right num">₹{formatPrice(row.unit_cost)}</td>
                      <td>
                        <div>{row.reason}</div>
                        <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                          Req: {row.requested_by_name}
                          {row.reviewed_by_name ? ` · Rev: ${row.reviewed_by_name}` : ""}
                          {row.journal_entry_number ? ` · GL ${row.journal_entry_number}` : ""}
                        </div>
                      </td>
                      <td>
                        <span className={`badge ${STATUS_BADGES[row.status] || "badge-neutral"}`}>
                          {row.status}
                        </span>
                      </td>
                      <td className="text-center">
                        {row.status === "PENDING_APPROVAL" ? (
                          <div style={{ display: "flex", gap: 6, justifyContent: "center", flexWrap: "wrap" }}>
                            {!isSelf ? (
                              <>
                                <button
                                  type="button"
                                  className="btn btn-primary btn-sm"
                                  onClick={() => {
                                    setReviewNote("");
                                    setReviewAction({ mode: "approve", row });
                                  }}
                                >
                                  Approve
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-sm"
                                  onClick={() => {
                                    setReviewNote("");
                                    setReviewAction({ mode: "reject", row });
                                  }}
                                >
                                  Reject
                                </button>
                              </>
                            ) : (
                              <span className="badge badge-neutral" title="Creators cannot approve their own stock adjustment">
                                Awaiting 2nd Reviewer
                              </span>
                            )}
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() => {
                                setReviewNote("");
                                setReviewAction({ mode: "cancel", row });
                              }}
                            >
                              Cancel
                            </button>
                          </div>
                        ) : (
                          <span style={{ color: "var(--text-muted)", fontSize: "0.78rem" }}>—</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>

        <div className="table-footer">
          <div>Total adjustments: {total}</div>
          <div className="pagination-group">
            <button type="button" className="page-btn" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
              &lt;
            </button>
            <span style={{ fontSize: "0.82rem", padding: "0 6px" }}>
              Page {page} of {totalPages}
            </span>
            <button type="button" className="page-btn" disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)}>
              &gt;
            </button>
          </div>
        </div>
      </div>

      {modalOpen && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="New Stock Adjustment">
          <div className="modal-panel" style={{ maxWidth: 640 }}>
            <div className="modal-header">
              <h3 style={{ margin: 0 }}>Request Stock Adjustment</h3>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setModalOpen(false)}>
                <X size={16} />
              </button>
            </div>
            <form onSubmit={handleCreateRequest}>
              <div className="modal-body" style={{ display: "grid", gap: 12 }}>
                {modalError && (
                  <div className="alert alert-error">
                    <AlertCircle size={16} />
                    <span>{modalError}</span>
                  </div>
                )}

                <div className="wizard-grid">
                  <div className="field" style={{ gridColumn: "1 / -1" }}>
                    <label htmlFor="adj-product">Product *</label>
                    <select
                      id="adj-product"
                      className="select"
                      value={productId}
                      onChange={(e) => handleProductChange(e.target.value)}
                    >
                      <option value="">Select active product...</option>
                      {activeGoods.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name} ({p.sku}) — On hand: {formatQuantity(p.quantity_on_hand)} {p.base_uom}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="field">
                    <label htmlFor="adj-type">Adjustment Type *</label>
                    <select
                      id="adj-type"
                      className="select"
                      value={adjustmentType}
                      onChange={(e) => setAdjustmentType(e.target.value)}
                    >
                      <option value="ADJUSTMENT_IN">Add Stock (+)</option>
                      <option value="ADJUSTMENT_OUT">Reduce Stock (-)</option>
                    </select>
                  </div>

                  <div className="field">
                    <label htmlFor="adj-date">Effective Date *</label>
                    <input
                      id="adj-date"
                      type="date"
                      className="input"
                      value={effectiveDate}
                      onChange={(e) => setEffectiveDate(e.target.value)}
                    />
                  </div>

                  <div className="field">
                    <label htmlFor="adj-qty">Quantity *</label>
                    <input
                      id="adj-qty"
                      type="number"
                      step="0.001"
                      min="0.001"
                      className="input"
                      value={enteredQty}
                      onChange={(e) => setEnteredQty(e.target.value)}
                      placeholder="e.g. 5"
                    />
                  </div>

                  <div className="field">
                    <label htmlFor="adj-uom">Unit *</label>
                    <select
                      id="adj-uom"
                      className="select"
                      value={enteredUom || selectedProduct?.base_uom || ""}
                      onChange={(e) => setEnteredUom(e.target.value)}
                    >
                      {uomOptions.map((u) => (
                        <option key={u} value={u}>
                          {u}
                        </option>
                      ))}
                    </select>
                  </div>

                  {adjustmentType === "ADJUSTMENT_IN" && (
                    <div className="field" style={{ gridColumn: "1 / -1" }}>
                      <label htmlFor="adj-cost">Unit Cost (₹ per base {selectedProduct?.base_uom || "unit"})</label>
                      <input
                        id="adj-cost"
                        type="number"
                        step="0.0001"
                        min="0"
                        className="input"
                        value={unitCost}
                        onChange={(e) => setUnitCost(e.target.value)}
                      />
                    </div>
                  )}

                  {(selectedProduct?.track_batch || productBatches.length > 0) && (
                    <>
                      <div className="field" style={{ gridColumn: "1 / -1" }}>
                        <label htmlFor="adj-batch">
                          Existing Batch {selectedProduct?.track_batch && adjustmentType === "ADJUSTMENT_OUT" ? "*" : "(Optional)"}
                        </label>
                        <select
                          id="adj-batch"
                          className="select"
                          value={batchId}
                          onChange={(e) => setBatchId(e.target.value)}
                        >
                          <option value="">
                            {adjustmentType === "ADJUSTMENT_IN" ? "Create new batch below..." : "Select batch..."}
                          </option>
                          {productBatches.map((b) => (
                            <option key={b.id} value={b.id}>
                              {b.batch_number} — Stock: {formatQuantity(b.quantity_on_hand)} (Exp: {b.expiry_date || "N/A"})
                            </option>
                          ))}
                        </select>
                      </div>

                      {adjustmentType === "ADJUSTMENT_IN" && !batchId && selectedProduct?.track_batch && (
                        <>
                          <div className="field">
                            <label htmlFor="adj-new-batch">New Batch Number *</label>
                            <input
                              id="adj-new-batch"
                              className="input"
                              value={newBatchNumber}
                              onChange={(e) => setNewBatchNumber(e.target.value)}
                              placeholder="e.g. ADJ-B01"
                            />
                          </div>
                          {selectedProduct?.track_expiry && (
                            <div className="field">
                              <label htmlFor="adj-new-exp">New Expiry Date *</label>
                              <input
                                id="adj-new-exp"
                                type="date"
                                className="input"
                                value={newExpiryDate}
                                onChange={(e) => setNewExpiryDate(e.target.value)}
                              />
                            </div>
                          )}
                        </>
                      )}
                    </>
                  )}

                  <div className="field" style={{ gridColumn: "1 / -1" }}>
                    <label htmlFor="adj-reason">Mandatory Reason *</label>
                    <input
                      id="adj-reason"
                      className="input"
                      value={reason}
                      onChange={(e) => setReason(e.target.value)}
                      placeholder="e.g. Physical cycle count variance, damaged package write-off, expired disposal"
                    />
                  </div>
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setModalOpen(false)}>
                  Close
                </button>
                <button type="submit" className="btn btn-primary" disabled={submitting}>
                  {submitting ? "Submitting..." : "Submit Adjustment Request"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {reviewAction && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Review Stock Adjustment">
          <div className="modal-panel" style={{ maxWidth: 480 }}>
            <div className="modal-header">
              <h3 style={{ margin: 0 }}>
                {reviewAction.mode === "approve"
                  ? `Approve ${reviewAction.row.adjustment_number}`
                  : reviewAction.mode === "reject"
                    ? `Reject ${reviewAction.row.adjustment_number}`
                    : `Cancel ${reviewAction.row.adjustment_number}`}
              </h3>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setReviewAction(null)}>
                <X size={16} />
              </button>
            </div>
            <div className="modal-body" style={{ display: "grid", gap: 10 }}>
              <div style={{ fontSize: "0.86rem" }}>
                Product: <strong>{reviewAction.row.product_name}</strong> (
                {reviewAction.row.adjustment_type === "ADJUSTMENT_IN" ? "+" : "-"}
                {formatQuantity(reviewAction.row.base_quantity)} {reviewAction.row.base_uom})
              </div>
              <div className="field">
                <label htmlFor="rev-note">Review Note (Optional)</label>
                <input
                  id="rev-note"
                  className="input"
                  value={reviewNote}
                  onChange={(e) => setReviewNote(e.target.value)}
                  placeholder="Verification remarks for audit log"
                />
              </div>
            </div>
            <div className="modal-footer">
              <button type="button" className="btn btn-secondary" onClick={() => setReviewAction(null)}>
                Back
              </button>
              <button
                type="button"
                className={`btn ${reviewAction.mode === "reject" ? "btn-danger" : "btn-primary"}`}
                disabled={reviewBusy}
                onClick={handleConfirmReview}
              >
                {reviewBusy ? "Processing..." : `Confirm ${reviewAction.mode.toUpperCase()}`}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

