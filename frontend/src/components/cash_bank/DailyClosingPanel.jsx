import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  Calculator,
  CheckCircle2,
  Download,
  FileSpreadsheet,
  Lock,
  RefreshCw,
  RotateCcw,
} from "lucide-react";
import { apiDownload, apiRequest } from "../../api/client";
import ConfirmDialog from "../ConfirmDialog";
import DataTable from "../DataTable";
import { formatCurrency, formatPrice } from "../../utils/formatters";
import {
  CASH_DENOMINATIONS,
  computeDenominationTotal,
  getReconBadgeClass,
} from "../../utils/cashBankHelpers";

export default function DailyClosingPanel({ canClose, canApproveClosing, canExport }) {
  const [closingDate, setClosingDate] = useState(new Date().toISOString().slice(0, 10));
  const [preview, setPreview] = useState(null);
  const [history, setHistory] = useState([]);
  const [denominations, setDenominations] = useState({});
  const [actualCash, setActualCash] = useState("");
  const [notes, setNotes] = useState("");
  const [postAdj, setPostAdj] = useState(false);

  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [exporting, setExporting] = useState("");
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");
  const [reopenTarget, setReopenTarget] = useState(null);

  const loadClosing = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [prevRes, histRes] = await Promise.all([
        apiRequest("/api/cash-bank/daily-closing/preview", {
          params: { closing_date: closingDate },
        }),
        apiRequest("/api/cash-bank/daily-closings", { params: { limit: 30 } }),
      ]);
      setPreview(prevRes);
      setHistory(histRes || []);
      if (prevRes?.existing_closing) {
        setActualCash(String(prevRes.existing_closing.actual_cash_counted));
        setDenominations(prevRes.existing_closing.denomination_breakdown || {});
        setNotes(prevRes.existing_closing.notes || "");
      } else {
        setActualCash(String(prevRes?.expected_closing_cash ?? "0.00"));
        setDenominations({});
        setNotes("");
      }
      setPostAdj(false);
    } catch (err) {
      setError(err.message || "Unable to load daily closing summary.");
    } finally {
      setLoading(false);
    }
  }, [closingDate]);

  useEffect(() => {
    loadClosing();
  }, [loadClosing]);

  function handleDenomChange(key, rawVal) {
    const clean = rawVal === "" ? "" : Math.max(0, Math.floor(Number(rawVal) || 0));
    const next = { ...denominations };
    if (clean === "" || clean === 0) {
      delete next[key];
    } else {
      next[key] = clean;
    }
    setDenominations(next);
    const total = computeDenominationTotal(next);
    setActualCash(total.toFixed(2));
  }

  async function handleSubmitClose(e) {
    e.preventDefault();
    setSubmitting(true);
    setError("");
    setSuccessMsg("");
    try {
      const cleanDenom = Object.keys(denominations).length > 0 ? denominations : null;
      const res = await apiRequest("/api/cash-bank/daily-closings", {
        method: "POST",
        body: {
          closing_date: closingDate,
          actual_cash_counted: Number(actualCash || 0).toFixed(2),
          denomination_breakdown: cleanDenom,
          notes: notes.trim() || null,
          post_variance_adjustment: postAdj,
        },
      });
      setSuccessMsg(`Closed cash drawer for ${res.closing_date} (Difference: ${formatCurrency(res.cash_difference)}).`);
      await loadClosing();
    } catch (err) {
      setError(err.message || "Unable to submit daily closing.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleExport(fmt) {
    setExporting(fmt);
    setError("");
    try {
      await apiDownload(`/api/cash-bank/daily-closing/export/${fmt}`, {
        params: { closing_date: closingDate },
        defaultFilename: `daily-closing-${closingDate}.${fmt}`,
      });
    } catch (err) {
      setError(err.message || "Export failed.");
    } finally {
      setExporting("");
    }
  }

  const expected = Number(preview?.expected_closing_cash || 0);
  const counted = Number(actualCash || 0);
  const liveDiff = Number((counted - expected).toFixed(2));
  const isClosed = Boolean(preview?.is_already_closed);

  return (
    <div>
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

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-header" style={{ flexWrap: "wrap", gap: 10 }}>
          <div>
            <h2 className="card-title">Daily Cash, UPI &amp; Bank Closing</h2>
            <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
              Reconcile physical drawer cash against GL Account 1010 and review daily UPI/Bank totals
            </div>
          </div>
          <div className="toolbar-group">
            <input
              type="date"
              className="input"
              style={{ width: 155 }}
              value={closingDate}
              onChange={(e) => setClosingDate(e.target.value)}
            />
            <button type="button" className="btn btn-secondary btn-sm" onClick={loadClosing} disabled={loading}>
              <RefreshCw size={14} /> Refresh
            </button>
            {canExport && (
              <>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => handleExport("xlsx")}
                  disabled={!!exporting}
                >
                  <FileSpreadsheet size={14} /> Excel
                </button>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={() => handleExport("pdf")}
                  disabled={!!exporting}
                >
                  <Download size={14} /> PDF
                </button>
              </>
            )}
          </div>
        </div>

        {preview && (
          <div style={{ padding: "0 16px 16px" }}>
            <div className="kpi-grid kpi-grid-4" style={{ marginBottom: 14 }}>
              <div className="kpi-card">
                <div className="kpi-label">Opening Cash (1010)</div>
                <div className="kpi-value num">{formatCurrency(preview.opening_cash_balance)}</div>
                <div className="kpi-sub">Before {preview.closing_date}</div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Daily Cash In / Out</div>
                <div className="kpi-value num" style={{ fontSize: "1.05rem" }}>
                  +{formatPrice(preview.cash_receipts_total)} / -{formatPrice(preview.cash_payments_total)}
                </div>
                <div className="kpi-sub">{preview.cash_entries_count} posted cash entries</div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Expected Closing Cash</div>
                <div className="kpi-value num" style={{ color: "#123B63" }}>
                  {formatCurrency(preview.expected_closing_cash)}
                </div>
                <div className="kpi-sub">
                  Status:{" "}
                  <span className={`badge ${isClosed ? "badge-success" : "badge-warn"}`}>
                    {isClosed ? "CLOSED" : "OPEN"}
                  </span>
                </div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Daily UPI &amp; Bank Summary</div>
                <div style={{ fontSize: "0.82rem", marginTop: 4 }}>
                  UPI Coll: <strong>₹{formatPrice(preview.upi_collected_total)}</strong> (Pend: ₹
                  {formatPrice(preview.upi_pending_total)})
                </div>
                <div style={{ fontSize: "0.82rem", marginTop: 2 }}>
                  Bank In/Out: +{formatPrice(preview.bank_deposits_total)} / -
                  {formatPrice(preview.bank_withdrawals_total)}
                </div>
              </div>
            </div>

            {isClosed && preview.existing_closing ? (
              <div
                style={{
                  border: "1px solid #BCE3C7",
                  background: "#F4FBF6",
                  borderRadius: 8,
                  padding: 14,
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  flexWrap: "wrap",
                  gap: 12,
                }}
              >
                <div>
                  <strong style={{ color: "#15803D", display: "flex", alignItems: "center", gap: 6 }}>
                    <Lock size={15} /> Day Closed by {preview.existing_closing.closed_by_name}
                  </strong>
                  <div style={{ fontSize: "0.84rem", marginTop: 4 }}>
                    Actual Counted: <strong>{formatCurrency(preview.existing_closing.actual_cash_counted)}</strong>{" "}
                    · Difference:{" "}
                    <strong style={{ color: Number(preview.existing_closing.cash_difference) === 0 ? "#15803D" : "#B91C1C" }}>
                      {formatCurrency(preview.existing_closing.cash_difference)}
                    </strong>
                    {preview.existing_closing.adjustment_journal_number && (
                      <span> · Adjustment JE: {preview.existing_closing.adjustment_journal_number}</span>
                    )}
                  </div>
                  {preview.existing_closing.notes && (
                    <div style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginTop: 2 }}>
                      Note: {preview.existing_closing.notes}
                    </div>
                  )}
                </div>
                {canApproveClosing && (
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => setReopenTarget(preview.existing_closing)}
                  >
                    <RotateCcw size={14} /> Reopen Day
                  </button>
                )}
              </div>
            ) : (
              canClose && (
                <form onSubmit={handleSubmitClose} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: 14 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 10 }}>
                    <Calculator size={15} />
                    <strong style={{ fontSize: "0.88rem" }}>Physical Cash Count &amp; Denominations</strong>
                  </div>
                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "repeat(auto-fit, minmax(115px, 1fr))",
                      gap: 8,
                      marginBottom: 12,
                    }}
                  >
                    {CASH_DENOMINATIONS.map((d) => (
                      <div key={d.key} className="field" style={{ marginBottom: 0 }}>
                        <label style={{ fontSize: "0.74rem" }}>{d.label}</label>
                        <input
                          type="number"
                          min="0"
                          step="1"
                          className="input text-right"
                          placeholder="0"
                          value={denominations[d.key] ?? ""}
                          onChange={(e) => handleDenomChange(d.key, e.target.value)}
                        />
                      </div>
                    ))}
                  </div>

                  <div className="form-grid-3" style={{ alignItems: "end" }}>
                    <div className="field">
                      <label>Actual Physical Cash Counted (₹) *</label>
                      <input
                        type="number"
                        step="0.01"
                        min="0"
                        className="input text-right"
                        value={actualCash}
                        onChange={(e) => setActualCash(e.target.value)}
                        required
                      />
                    </div>
                    <div className="field">
                      <label>Cash Difference (Counted - Expected)</label>
                      <div
                        className="input text-right num"
                        style={{
                          fontWeight: 700,
                          background: liveDiff === 0 ? "#F4FBF6" : "#FFF5F5",
                          color: liveDiff === 0 ? "#15803D" : "#B91C1C",
                        }}
                      >
                        {formatCurrency(liveDiff)}
                      </div>
                    </div>
                    <div className="field">
                      <label>Closing Remarks</label>
                      <input
                        className="input"
                        placeholder="Optional variance explanation or note"
                        value={notes}
                        onChange={(e) => setNotes(e.target.value)}
                      />
                    </div>
                  </div>

                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                    {canApproveClosing && liveDiff !== 0 ? (
                      <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: "0.82rem", cursor: "pointer" }}>
                        <input
                          type="checkbox"
                          checked={postAdj}
                          onChange={(e) => setPostAdj(e.target.checked)}
                        />
                        Post authorized Cash Over/Short GL Adjustment (5320 ↔ 1010)
                      </label>
                    ) : (
                      <span style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                        Closing locks cash summary snapshot with audit log.
                      </span>
                    )}
                    <button type="submit" className="btn btn-primary" disabled={submitting}>
                      {submitting ? "Closing..." : `Submit Daily Closing (${closingDate})`}
                    </button>
                  </div>
                </form>
              )
            )}
          </div>
        )}
      </div>

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Daily Closing History</h2>
        </div>
        <DataTable
          columns={[
            { key: "dt", label: "Closing Date", render: (r) => <strong>{r.closing_date}</strong> },
            {
              key: "st",
              label: "Status",
              render: (r) => <span className={`badge ${getReconBadgeClass(r.status)}`}>{r.status}</span>,
            },
            { key: "open", label: "Opening", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.opening_cash_balance) },
            { key: "rec", label: "Cash In", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.cash_receipts_total) },
            { key: "pay", label: "Cash Out", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.cash_payments_total) },
            { key: "exp", label: "Expected", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.expected_closing_cash) },
            { key: "act", label: "Counted", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => <strong>{formatPrice(r.actual_cash_counted)}</strong> },
            {
              key: "diff",
              label: "Variance",
              headerClassName: "text-right",
              cellClassName: "text-right num",
              render: (r) => (
                <strong style={{ color: Number(r.cash_difference) === 0 ? "#15803D" : "#B91C1C" }}>
                  {formatPrice(r.cash_difference)}
                </strong>
              ),
            },
            { key: "by", label: "Closed By", render: (r) => r.closed_by_name },
          ]}
          rows={history}
          rowKey={(r) => r.id}
          loading={loading}
          emptyMessage="No daily cash closings submitted yet."
        />
      </div>

      {reopenTarget && (
        <ConfirmDialog
          isOpen
          title={`Reopen Closing ${reopenTarget.closing_date}`}
          message="Reopening marks the existing closing REOPENED in the audit log so a corrected closing can be submitted. Enter reason:"
          confirmLabel="Reopen Day"
          requireReason
          onCancel={() => setReopenTarget(null)}
          onConfirm={async (reason) => {
            try {
              setError("");
              await apiRequest(`/api/cash-bank/daily-closings/${reopenTarget.id}/reopen`, {
                method: "POST",
                body: { reason },
              });
              setSuccessMsg(`Reopened ${reopenTarget.closing_date}.`);
              setReopenTarget(null);
              await loadClosing();
            } catch (err) {
              setError(err.message || "Unable to reopen closing.");
              setReopenTarget(null);
            }
          }}
        />
      )}
    </div>
  );
}
