import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Download,
  FileSpreadsheet,
  RefreshCw,
  Search,
  X,
} from "lucide-react";
import { apiDownload, apiRequest } from "../../api/client";
import DataTable from "../DataTable";
import { formatCurrency, formatPrice } from "../../utils/formatters";
import { getReconBadgeClass } from "../../utils/cashBankHelpers";

export default function UpiTransactionsPanel({ canConfirmSettlement, canExport }) {
  const today = new Date().toISOString().slice(0, 10);
  const [fromDate, setFromDate] = useState(`${today.slice(0, 7)}-01`);
  const [toDate, setToDate] = useState(today);
  const [direction, setDirection] = useState("");
  const [settlementStatus, setSettlementStatus] = useState("");
  const [reconStatus, setReconStatus] = useState("");
  const [search, setSearch] = useState("");

  const [data, setData] = useState(null);
  const [banks, setBanks] = useState([]);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState("");
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");

  const [confirmTarget, setConfirmTarget] = useState(null);
  const [confirmForm, setConfirmForm] = useState({ bank_account_id: "", reference_number: "", settlement_date: today });
  const [confirming, setConfirming] = useState(false);

  const loadUpi = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [upiRes, bankRes] = await Promise.all([
        apiRequest("/api/cash-bank/upi-transactions", {
          params: {
            from_date: fromDate || undefined,
            to_date: toDate || undefined,
            direction: direction || undefined,
            settlement_status: settlementStatus || undefined,
            reconciliation_status: reconStatus || undefined,
            search: search.trim() || undefined,
          },
        }),
        apiRequest("/api/cash-bank/bank-accounts"),
      ]);
      setData(upiRes);
      setBanks(bankRes || []);
    } catch (err) {
      setError(err.message || "Unable to load UPI transactions.");
    } finally {
      setLoading(false);
    }
  }, [direction, fromDate, reconStatus, search, settlementStatus, toDate]);

  useEffect(() => {
    loadUpi();
  }, [loadUpi]);

  async function handleConfirmSubmit(e) {
    e.preventDefault();
    if (!confirmTarget) return;
    setConfirming(true);
    setError("");
    try {
      await apiRequest(`/api/billing/receipts/${confirmTarget.source_id}/confirm`, {
        method: "POST",
        body: {
          bank_account_id: confirmForm.bank_account_id || null,
          reference_number: confirmForm.reference_number.trim() || null,
          settlement_date: confirmForm.settlement_date || null,
        },
      });
      setSuccessMsg(`Confirmed UPI settlement for ${confirmTarget.document_number}.`);
      setConfirmTarget(null);
      await loadUpi();
    } catch (err) {
      setError(err.message || "Unable to confirm UPI settlement.");
    } finally {
      setConfirming(false);
    }
  }

  async function handleExport(fmt) {
    setExporting(fmt);
    setError("");
    try {
      await apiDownload(`/api/cash-bank/upi-transactions/export/${fmt}`, {
        params: {
          from_date: fromDate || undefined,
          to_date: toDate || undefined,
          direction: direction || undefined,
          settlement_status: settlementStatus || undefined,
          reconciliation_status: reconStatus || undefined,
          search: search.trim() || undefined,
        },
        defaultFilename: `upi-register-${fromDate}-to-${toDate}.${fmt}`,
      });
    } catch (err) {
      setError(err.message || "Export failed.");
    } finally {
      setExporting("");
    }
  }

  const s = data?.summary;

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

      {s && (
        <div className="kpi-grid kpi-grid-4" style={{ marginBottom: 16 }}>
          <div className="kpi-card">
            <div className="kpi-label">Confirmed UPI Collections</div>
            <div className="kpi-value num" style={{ color: "#15803D" }}>
              {formatCurrency(s.confirmed_collections)}
            </div>
            <div className="kpi-sub">Total collections incl. pending: {formatCurrency(s.total_collections_all)}</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Pending Offline Verification</div>
            <div className="kpi-value num" style={{ color: "#B7791F" }}>
              {formatCurrency(s.pending_verification_collections)}
            </div>
            <div className="kpi-sub">{s.pending_count} receipts awaiting settlement verification</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">UPI Outflows &amp; Refunds</div>
            <div className="kpi-value num" style={{ color: "#B91C1C" }}>
              {formatCurrency(s.total_outflows)}
            </div>
            <div className="kpi-sub">
              Exp: {formatPrice(s.upi_expenses)} · Sup: {formatPrice(s.upi_supplier_payments)} · Ref: {formatPrice(s.upi_refunds)}
            </div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Bank Statement Match Status</div>
            <div className="kpi-value num">{formatCurrency(s.matched_to_bank_amount)}</div>
            <div className="kpi-sub">
              {s.matched_count} matched · {s.unmatched_count} unmatched ({formatCurrency(s.unmatched_amount)})
            </div>
          </div>
        </div>
      )}

      <div className="card">
        <div className="card-header" style={{ flexWrap: "wrap", gap: 10 }}>
          <div>
            <h2 className="card-title">UPI Collections, Refunds &amp; Reconciliation Register</h2>
            <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
              Track UPI UTR references, pending verifications, and bank statement matching across receipts, expenses, suppliers &amp; refunds
            </div>
          </div>
          <div className="toolbar-group">
            <button type="button" className="btn btn-secondary btn-sm" onClick={loadUpi} disabled={loading}>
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

        <div className="filter-bar" style={{ padding: "0 16px 12px" }}>
          <div className="filter-search">
            <div className="input-icon-wrap">
              <Search size={15} className="input-icon-left" />
              <input
                type="search"
                className="input input-with-icon"
                placeholder="Search UTR reference, doc no., party..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
          </div>
          <input type="date" className="input" style={{ width: 145 }} value={fromDate} onChange={(e) => setFromDate(e.target.value)} />
          <input type="date" className="input" style={{ width: 145 }} value={toDate} onChange={(e) => setToDate(e.target.value)} />
          <select className="select" style={{ width: 130 }} value={direction} onChange={(e) => setDirection(e.target.value)}>
            <option value="">All Directions</option>
            <option value="INFLOW">Collections</option>
            <option value="OUTFLOW">Payments/Refunds</option>
          </select>
          <select className="select" style={{ width: 165 }} value={settlementStatus} onChange={(e) => setSettlementStatus(e.target.value)}>
            <option value="">All Settlement Status</option>
            <option value="CONFIRMED">Confirmed</option>
            <option value="PENDING_VERIFICATION">Pending Verification</option>
            <option value="POSTED">Posted</option>
          </select>
          <select className="select" style={{ width: 165 }} value={reconStatus} onChange={(e) => setReconStatus(e.target.value)}>
            <option value="">All Bank Match</option>
            <option value="MATCHED">Bank Matched</option>
            <option value="PARTIAL">Partial</option>
            <option value="UNMATCHED">Unmatched</option>
            <option value="PENDING_SETTLEMENT">Pending Settlement</option>
          </select>
        </div>

        <DataTable
          columns={[
            { key: "dt", label: "Date", render: (r) => r.transaction_date },
            {
              key: "doc",
              label: "Document / Type",
              cellClassName: "num",
              render: (r) => (
                <div>
                  <strong>{r.document_number}</strong>
                  <div style={{ fontSize: "0.71rem", color: "var(--text-muted)" }}>{r.source_type}</div>
                </div>
              ),
            },
            { key: "party", label: "Party / Bank", render: (r) => (
              <div>
                <div style={{ fontWeight: 500 }}>{r.party_name}</div>
                <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>{r.bank_account_name || "Unassigned Bank (1020)"}</div>
              </div>
            ) },
            { key: "utr", label: "UTR / Ref", cellClassName: "num", render: (r) => r.upi_reference || "—" },
            {
              key: "amt",
              label: "Amount (₹)",
              headerClassName: "text-right",
              cellClassName: "text-right num",
              render: (r) => (
                <strong style={{ color: r.direction === "INFLOW" ? "#15803D" : "#B91C1C" }}>
                  {r.direction === "INFLOW" ? "+" : "-"}{formatPrice(r.amount)}
                </strong>
              ),
            },
            {
              key: "st",
              label: "Settlement",
              render: (r) => <span className={`badge ${getReconBadgeClass(r.settlement_status)}`}>{r.settlement_status}</span>,
            },
            {
              key: "recon",
              label: "Bank Match",
              render: (r) => (
                <div>
                  <span className={`badge ${getReconBadgeClass(r.reconciliation_status)}`}>{r.reconciliation_status}</span>
                  {r.matched_statement_refs?.length > 0 && (
                    <div style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>{r.matched_statement_refs.join(", ")}</div>
                  )}
                </div>
              ),
            },
            {
              key: "act",
              label: "Action",
              headerClassName: "text-right",
              cellClassName: "text-right",
              render: (r) =>
                r.source_type === "CUSTOMER_RECEIPT" && r.settlement_status === "PENDING_VERIFICATION" && canConfirmSettlement ? (
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() => {
                      setConfirmTarget(r);
                      setConfirmForm({
                        bank_account_id: r.bank_account_id || banks[0]?.id || "",
                        reference_number: r.upi_reference || "",
                        settlement_date: r.transaction_date || today,
                      });
                    }}
                  >
                    Confirm UPI
                  </button>
                ) : null,
            },
          ]}
          rows={data?.items || []}
          rowKey={(r) => `${r.source_type}-${r.source_id}`}
          loading={loading}
          emptyMessage="No UPI transactions found in this period."
        />
      </div>

      {confirmTarget && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 460 }}>
            <div className="modal-header">
              <h3>Confirm UPI Settlement — {confirmTarget.document_number}</h3>
              <button type="button" className="icon-btn" onClick={() => setConfirmTarget(null)}>
                <X size={16} />
              </button>
            </div>
            <form onSubmit={handleConfirmSubmit}>
              <div className="modal-body">
                <p style={{ fontSize: "0.84rem", marginTop: 0 }}>
                  Confirming settlement of <strong>{formatCurrency(confirmTarget.amount)}</strong> from{" "}
                  <strong>{confirmTarget.party_name}</strong> posts GL Bank/AR entries and creates a deposit in the selected bank account.
                </p>
                <div className="field">
                  <label>Deposit Bank Account</label>
                  <select
                    className="select"
                    value={confirmForm.bank_account_id}
                    onChange={(e) => setConfirmForm((f) => ({ ...f, bank_account_id: e.target.value }))}
                  >
                    <option value="">Default Bank Control (1020)</option>
                    {banks.map((b) => (
                      <option key={b.id} value={b.id}>
                        {b.account_name} ({b.bank_name})
                      </option>
                    ))}
                  </select>
                </div>
                <div className="form-grid-2">
                  <div className="field">
                    <label>UTR / Reference No.</label>
                    <input
                      className="input"
                      placeholder="12-digit UPI UTR"
                      value={confirmForm.reference_number}
                      onChange={(e) => setConfirmForm((f) => ({ ...f, reference_number: e.target.value }))}
                    />
                  </div>
                  <div className="field">
                    <label>Settlement Date</label>
                    <input
                      type="date"
                      className="input"
                      value={confirmForm.settlement_date}
                      onChange={(e) => setConfirmForm((f) => ({ ...f, settlement_date: e.target.value }))}
                      required
                    />
                  </div>
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setConfirmTarget(null)}>Cancel</button>
                <button type="submit" className="btn btn-primary" disabled={confirming}>
                  {confirming ? "Confirming..." : "Confirm & Post"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
