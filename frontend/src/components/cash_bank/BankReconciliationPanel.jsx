import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Download,
  FileSpreadsheet,
  FileUp,
  Link2,
  RefreshCw,
  ShieldAlert,
  Unlink,
  X,
} from "lucide-react";
import { apiDownload, apiRequest } from "../../api/client";
import ConfirmDialog from "../ConfirmDialog";
import DataTable from "../DataTable";
import { formatCurrency, formatPrice } from "../../utils/formatters";
import { getReconBadgeClass, maskAccountDisplay } from "../../utils/cashBankHelpers";

export default function BankReconciliationPanel({ canReconcile, canExport }) {
  const today = new Date().toISOString().slice(0, 10);
  const fileInputRef = useRef(null);

  const [banks, setBanks] = useState([]);
  const [selectedBankId, setSelectedBankId] = useState("");
  const [asOfDate, setAsOfDate] = useState(today);
  const [matchStatusFilter, setMatchStatusFilter] = useState("");

  const [brs, setBrs] = useState(null);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState("");
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");

  // Import Preview state
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewData, setPreviewData] = useState(null);
  const [autoMatch, setAutoMatch] = useState(true);
  const [skipDuplicates, setSkipDuplicates] = useState(true);
  const [committingImport, setCommittingImport] = useState(false);

  // Manual Match Modal state
  const [matchLine, setMatchLine] = useState(null);
  const [candidates, setCandidates] = useState([]);
  const [loadingCandidates, setLoadingCandidates] = useState(false);
  const [selectedAllocs, setSelectedAllocs] = useState({});
  const [matchNotes, setMatchNotes] = useState("");
  const [submittingMatch, setSubmittingMatch] = useState(false);

  // Unmatch / Ignore Confirm Dialog
  const [confirmAction, setConfirmAction] = useState(null); // { type: 'unmatch'|'ignore', line }
  const [confirmBusy, setConfirmBusy] = useState(false);

  const loadBanks = useCallback(async () => {
    try {
      const list = await apiRequest("/api/cash-bank/bank-accounts");
      const items = list || [];
      setBanks(items);
      setSelectedBankId((prev) => {
        if (prev && items.some((b) => b.id === prev)) return prev;
        return items[0]?.id || "";
      });
    } catch (err) {
      setError(err.message || "Unable to load bank accounts.");
    }
  }, []);

  useEffect(() => {
    loadBanks();
  }, [loadBanks]);

  const loadBrs = useCallback(async () => {
    if (!selectedBankId) {
      setBrs(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    setError("");
    try {
      const res = await apiRequest(`/api/cash-bank/reconciliation/${selectedBankId}`, {
        params: {
          as_of_date: asOfDate || undefined,
          match_status: matchStatusFilter || undefined,
        },
      });
      setBrs(res);
    } catch (err) {
      setError(err.message || "Unable to load Bank Reconciliation Statement.");
    } finally {
      setLoading(false);
    }
  }, [asOfDate, matchStatusFilter, selectedBankId]);

  useEffect(() => {
    loadBrs();
  }, [loadBrs]);

  async function handleFileSelected(e) {
    const file = e.target.files?.[0];
    if (!file || !selectedBankId) return;
    setPreviewLoading(true);
    setError("");
    setSuccessMsg("");
    setPreviewData(null);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await apiRequest(
        `/api/cash-bank/reconciliation/preview?bank_account_id=${encodeURIComponent(selectedBankId)}`,
        {
          method: "POST",
          body: fd,
        }
      );
      setPreviewData(res);
    } catch (err) {
      setError(err.message || "Unable to parse bank statement file.");
    } finally {
      setPreviewLoading(false);
    }
  }

  function clearPreview() {
    setPreviewData(null);
    if (fileInputRef.current) {
      fileInputRef.current.value = "";
    }
  }

  async function handleCommitImport() {
    if (!previewData || !selectedBankId) return;
    setCommittingImport(true);
    setError("");
    setSuccessMsg("");
    try {
      const summary = await apiRequest("/api/cash-bank/reconciliation/import", {
        method: "POST",
        body: {
          bank_account_id: selectedBankId,
          file_name: previewData.file_name,
          file_format: previewData.file_format,
          file_hash: previewData.file_hash,
          auto_match: autoMatch,
          skip_duplicates: skipDuplicates,
          lines: previewData.lines,
        },
      });
      setSuccessMsg(
        `Statement batch ${summary.import_batch_number} imported (${summary.imported_rows} lines imported, ${summary.duplicate_rows} duplicates skipped).`
      );
      clearPreview();
      await loadBrs();
    } catch (err) {
      setError(err.message || "Bank statement import failed.");
    } finally {
      setCommittingImport(false);
    }
  }

  async function openMatchModal(line) {
    setMatchLine(line);
    setCandidates([]);
    setSelectedAllocs({});
    setMatchNotes("");
    setLoadingCandidates(true);
    setError("");
    try {
      const res = await apiRequest(`/api/cash-bank/reconciliation/lines/${line.id}/candidates`);
      setCandidates(res || []);
    } catch (err) {
      setError(err.message || "Unable to load matching candidates.");
    } finally {
      setLoadingCandidates(false);
    }
  }

  function toggleCandidate(cand) {
    const key = `${cand.erp_source_type}:${cand.erp_source_id}`;
    setSelectedAllocs((prev) => {
      if (prev[key]) {
        const next = { ...prev };
        delete next[key];
        return next;
      }
      const lineRem = Number(matchLine?.remaining_amount || 0);
      const alreadyPicked = Object.values(prev).reduce((s, item) => s + Number(item.amount || 0), 0);
      const needed = Math.max(0, lineRem - alreadyPicked);
      const suggested = Math.min(Number(cand.available_amount || 0), needed > 0 ? needed : Number(cand.available_amount || 0));
      return {
        ...prev,
        [key]: {
          erp_source_type: cand.erp_source_type,
          erp_source_id: cand.erp_source_id,
          amount: suggested.toFixed(2),
        },
      };
    });
  }

  function updateAllocAmount(key, val) {
    setSelectedAllocs((prev) => ({
      ...prev,
      [key]: { ...prev[key], amount: val },
    }));
  }

  const selectedTotal = Object.values(selectedAllocs).reduce(
    (sum, item) => sum + (Number.isFinite(Number(item.amount)) ? Number(item.amount) : 0),
    0
  );

  async function handleSubmitMatch(e) {
    e.preventDefault();
    if (!matchLine) return;
    const allocations = Object.values(selectedAllocs)
      .filter((item) => Number(item.amount) > 0)
      .map((item) => ({
        erp_source_type: item.erp_source_type,
        erp_source_id: item.erp_source_id,
        matched_amount: Number(item.amount).toFixed(2),
      }));
    if (allocations.length === 0) {
      setError("Select at least one ERP transaction with a positive match amount.");
      return;
    }
    setSubmittingMatch(true);
    setError("");
    setSuccessMsg("");
    try {
      await apiRequest(`/api/cash-bank/reconciliation/lines/${matchLine.id}/match`, {
        method: "POST",
        body: {
          allocations,
          notes: matchNotes.trim() || null,
        },
      });
      setSuccessMsg(`Matched line #${matchLine.line_number} against ${allocations.length} ERP record(s).`);
      setMatchLine(null);
      await loadBrs();
    } catch (err) {
      setError(err.message || "Manual match failed.");
    } finally {
      setSubmittingMatch(false);
    }
  }

  async function handleConfirmDialog(reason) {
    if (!confirmAction) return;
    setConfirmBusy(true);
    setError("");
    setSuccessMsg("");
    try {
      if (confirmAction.type === "unmatch") {
        await apiRequest(`/api/cash-bank/reconciliation/lines/${confirmAction.line.id}/unmatch`, {
          method: "POST",
          body: { match_id: null, reason },
        });
        setSuccessMsg(`Unmatched statement line #${confirmAction.line.line_number}.`);
      } else if (confirmAction.type === "ignore") {
        await apiRequest(`/api/cash-bank/reconciliation/lines/${confirmAction.line.id}/ignore`, {
          method: "POST",
          body: { reason },
        });
        setSuccessMsg(`Marked statement line #${confirmAction.line.line_number} as ignored.`);
      }
      setConfirmAction(null);
      await loadBrs();
    } catch (err) {
      setError(err.message || "Reconciliation update failed.");
    } finally {
      setConfirmBusy(false);
    }
  }

  async function handleExport(fmt) {
    if (!selectedBankId) return;
    setExporting(fmt);
    setError("");
    try {
      await apiDownload(`/api/cash-bank/reconciliation/${selectedBankId}/export/${fmt}`, {
        params: { as_of_date: asOfDate || undefined },
        defaultFilename: `adinath-brs-${asOfDate}.${fmt}`,
      });
    } catch (err) {
      setError(err.message || `Failed to export BRS ${fmt.toUpperCase()}.`);
    } finally {
      setExporting("");
    }
  }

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

      {/* Bank Selector & Filter Bar */}
      <div className="card" style={{ marginBottom: 16 }}>
        <div
          className="filter-bar"
          style={{ padding: "12px 16px", flexWrap: "wrap", gap: 12, alignItems: "flex-end" }}
        >
          <div className="field" style={{ marginBottom: 0, minWidth: 230 }}>
            <label>Bank Account</label>
            <select
              className="select"
              value={selectedBankId}
              onChange={(e) => {
                setSelectedBankId(e.target.value);
                clearPreview();
              }}
            >
              {banks.length === 0 && <option value="">No bank accounts</option>}
              {banks.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.account_name} — {b.bank_name} ({maskAccountDisplay(b.masked_account_number)})
                </option>
              ))}
            </select>
          </div>

          <div className="field" style={{ marginBottom: 0 }}>
            <label>As Of Date</label>
            <input className="input" type="date" value={asOfDate} onChange={(e) => setAsOfDate(e.target.value)} />
          </div>

          <div className="field" style={{ marginBottom: 0 }}>
            <label>Match Status</label>
            <select className="select" value={matchStatusFilter} onChange={(e) => setMatchStatusFilter(e.target.value)}>
              <option value="">All Lines</option>
              <option value="UNMATCHED">Unmatched</option>
              <option value="PARTIAL">Partial</option>
              <option value="MATCHED">Matched</option>
              <option value="IGNORED">Ignored</option>
            </select>
          </div>

          <div className="toolbar-group" style={{ marginLeft: "auto" }}>
            <button type="button" className="btn btn-secondary btn-sm" onClick={loadBrs} disabled={loading || !selectedBankId}>
              <RefreshCw size={14} /> Refresh
            </button>
            {canExport && selectedBankId && (
              <>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => handleExport("xlsx")}
                  disabled={Boolean(exporting)}
                >
                  <FileSpreadsheet size={14} /> {exporting === "xlsx" ? "Exporting..." : "BRS Excel"}
                </button>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={() => handleExport("pdf")}
                  disabled={Boolean(exporting)}
                >
                  <Download size={14} /> {exporting === "pdf" ? "Exporting..." : "BRS A4 PDF"}
                </button>
              </>
            )}
          </div>
        </div>
      </div>

      {!selectedBankId && !loading && (
        <div className="card">
          <div className="empty-state">Create an active bank account in Bank Accounts or Settings to run statement reconciliation.</div>
        </div>
      )}

      {/* Statement CSV / XLSX Upload & Preview */}
      {canReconcile && selectedBankId && (
        <div className="card" style={{ marginBottom: 16 }}>
          <div className="card-header">
            <h2 className="card-title">Import Bank Statement (CSV / Excel)</h2>
            {previewData && (
              <button type="button" className="btn btn-secondary btn-sm" onClick={clearPreview}>
                <X size={14} /> Clear Preview
              </button>
            )}
          </div>
          <div style={{ padding: "12px 16px" }}>
            <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
              <label className="btn btn-primary btn-sm" style={{ cursor: previewLoading ? "wait" : "pointer" }}>
                <FileUp size={14} /> {previewLoading ? "Parsing Statement..." : "Select CSV / XLSX Statement"}
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".csv,.xlsx,.xlsm"
                  style={{ display: "none" }}
                  onChange={handleFileSelected}
                  disabled={previewLoading}
                />
              </label>
              <span style={{ fontSize: "0.84rem", color: "var(--text-muted)" }}>
                Expected columns: Date / Value Date, Description / Narration, Ref / Cheque / UTR, Debit / Withdrawal, Credit / Deposit, Balance.
              </span>
            </div>

            {previewData && (
              <div style={{ marginTop: 14 }}>
                {previewData.is_duplicate_file && (
                  <div className="alert alert-error" style={{ marginBottom: 12 }}>
                    <ShieldAlert size={16} />
                    <span>
                      <strong>Duplicate Statement File Detected:</strong> File <code>{previewData.file_name}</code> (SHA-256 already imported for this account). Re-importing the exact same statement file is blocked.
                    </span>
                  </div>
                )}

                <div className="kpi-grid" style={{ marginBottom: 12 }}>
                  <div className="kpi-card">
                    <div className="kpi-label">Total Parsed Rows</div>
                    <div className="kpi-value">{previewData.total_rows}</div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Valid New Rows</div>
                    <div className="kpi-value" style={{ color: "var(--success, #166534)" }}>{previewData.valid_new_rows}</div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Duplicates Detected</div>
                    <div className="kpi-value" style={{ color: previewData.duplicate_rows > 0 ? "#B45309" : "inherit" }}>
                      {previewData.duplicate_rows}
                    </div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Invalid Rows</div>
                    <div className="kpi-value" style={{ color: previewData.invalid_rows > 0 ? "#B91C1C" : "inherit" }}>
                      {previewData.invalid_rows}
                    </div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Auto-Match Candidates</div>
                    <div className="kpi-value">{previewData.auto_matchable_rows}</div>
                  </div>
                </div>

                <DataTable
                  columns={[
                    { key: "ln", label: "#", cellClassName: "num", render: (r) => r.line_number },
                    { key: "dt", label: "Date", render: (r) => r.transaction_date || "—" },
                    {
                      key: "desc",
                      label: "Description / Ref",
                      render: (r) => (
                        <div>
                          <div>{r.description}</div>
                          {(r.reference_number || r.upi_utr) && (
                            <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                              {r.reference_number ? `Ref: ${r.reference_number}` : ""}
                              {r.reference_number && r.upi_utr ? " | " : ""}
                              {r.upi_utr ? `UTR: ${r.upi_utr}` : ""}
                            </div>
                          )}
                        </div>
                      ),
                    },
                    {
                      key: "debit",
                      label: "Debit (₹)",
                      headerClassName: "text-right",
                      cellClassName: "text-right num",
                      render: (r) => (Number(r.debit_amount) > 0 ? formatPrice(r.debit_amount) : "—"),
                    },
                    {
                      key: "credit",
                      label: "Credit (₹)",
                      headerClassName: "text-right",
                      cellClassName: "text-right num",
                      render: (r) => (Number(r.credit_amount) > 0 ? formatPrice(r.credit_amount) : "—"),
                    },
                    {
                      key: "bal",
                      label: "Stmt Bal (₹)",
                      headerClassName: "text-right",
                      cellClassName: "text-right num",
                      render: (r) => (r.statement_balance != null ? formatPrice(r.statement_balance) : "—"),
                    },
                    {
                      key: "status",
                      label: "Validation & Match Hint",
                      render: (r) => {
                        if (r.validation_error) {
                          return <span className="badge badge-danger">{r.validation_error}</span>;
                        }
                        if (r.is_duplicate_in_db) {
                          return <span className="badge badge-warn">Duplicate in DB</span>;
                        }
                        if (r.is_duplicate_in_file) {
                          return <span className="badge badge-warn">Duplicate in File</span>;
                        }
                        if (r.suggested_candidate) {
                          return (
                            <span className="badge badge-success">
                              Match: {r.suggested_candidate.document_number} (Score {r.suggested_candidate.score})
                            </span>
                          );
                        }
                        return <span className="badge badge-neutral">New Unmatched</span>;
                      },
                    },
                  ]}
                  rows={previewData.lines || []}
                  rowKey={(r) => r.line_number}
                />

                <div
                  style={{
                    marginTop: 12,
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    flexWrap: "wrap",
                    gap: 12,
                  }}
                >
                  <div style={{ display: "flex", gap: 16, flexWrap: "wrap", fontSize: "0.86rem" }}>
                    <label style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      <input type="checkbox" checked={autoMatch} onChange={(e) => setAutoMatch(e.target.checked)} />
                      Auto-match high-confidence ERP transactions
                    </label>
                    <label style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      <input type="checkbox" checked={skipDuplicates} onChange={(e) => setSkipDuplicates(e.target.checked)} />
                      Skip duplicate statement lines
                    </label>
                  </div>

                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={handleCommitImport}
                    disabled={committingImport || previewData.is_duplicate_file || previewData.valid_new_rows === 0}
                  >
                    {committingImport ? "Importing..." : `Confirm & Import (${previewData.valid_new_rows} Valid Rows)`}
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Bank Reconciliation Statement Summary */}
      {brs && (
        <>
          <div className="kpi-grid" style={{ marginBottom: 16 }}>
            <div className="kpi-card">
              <div className="kpi-label">Book Closing Balance</div>
              <div className="kpi-value">{formatCurrency(brs.book_closing_balance)}</div>
              <div className="kpi-sub">As of {brs.as_of_date}</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Statement Closing Balance</div>
              <div className="kpi-value">
                {brs.statement_closing_balance != null ? formatCurrency(brs.statement_closing_balance) : "—"}
              </div>
              <div className="kpi-sub">Latest imported statement balance</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Derived Reconciled Balance</div>
              <div className="kpi-value">{formatCurrency(brs.derived_reconciled_balance)}</div>
              <div className="kpi-sub">
                +Book Deposits {formatPrice(brs.unreconciled_book_deposits)} / -Withdrawals{" "}
                {formatPrice(brs.unreconciled_book_withdrawals)}
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Reconciliation Difference</div>
              <div
                className="kpi-value"
                style={{
                  color:
                    brs.difference_against_statement == null
                      ? "inherit"
                      : Math.abs(Number(brs.difference_against_statement)) < 0.01
                      ? "var(--success, #166534)"
                      : "#B91C1C",
                }}
              >
                {brs.difference_against_statement != null ? formatCurrency(brs.difference_against_statement) : "—"}
              </div>
              <div className="kpi-sub">
                Matched: {brs.matched_line_count} | Partial: {brs.partial_line_count} | Unmatched: {brs.unmatched_line_count} | Ignored: {brs.ignored_line_count}
              </div>
            </div>
          </div>

          {/* Statement Lines Register */}
          <div className="card" style={{ marginBottom: 16 }}>
            <div className="card-header">
              <h2 className="card-title">Imported Bank Statement Lines</h2>
              <div style={{ fontSize: "0.84rem", color: "var(--text-muted)" }}>
                Unmatched Stmt Credits: {formatCurrency(brs.unmatched_statement_credits)} | Unmatched Stmt Debits:{" "}
                {formatCurrency(brs.unmatched_statement_debits)}
              </div>
            </div>
            <DataTable
              columns={[
                { key: "date", label: "Date", cellClassName: "num", render: (l) => l.transaction_date },
                {
                  key: "batch",
                  label: "Batch / #",
                  render: (l) => (
                    <span className="num" style={{ fontSize: "0.82rem" }}>
                      {l.import_batch_number} #{l.line_number}
                    </span>
                  ),
                },
                {
                  key: "desc",
                  label: "Description & Reference",
                  render: (l) => (
                    <div>
                      <div>{l.description}</div>
                      {(l.reference_number || l.upi_utr) && (
                        <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                          {l.reference_number ? `Ref: ${l.reference_number}` : ""}
                          {l.reference_number && l.upi_utr ? " | " : ""}
                          {l.upi_utr ? `UTR: ${l.upi_utr}` : ""}
                        </div>
                      )}
                      {l.reconciliation_notes && (
                        <div style={{ fontSize: "0.76rem", fontStyle: "italic", color: "var(--text-muted)" }}>
                          Note: {l.reconciliation_notes}
                        </div>
                      )}
                    </div>
                  ),
                },
                {
                  key: "debit",
                  label: "Debit (₹)",
                  headerClassName: "text-right",
                  cellClassName: "text-right num",
                  render: (l) => (Number(l.debit_amount) > 0 ? formatPrice(l.debit_amount) : "—"),
                },
                {
                  key: "credit",
                  label: "Credit (₹)",
                  headerClassName: "text-right",
                  cellClassName: "text-right num",
                  render: (l) => (Number(l.credit_amount) > 0 ? formatPrice(l.credit_amount) : "—"),
                },
                {
                  key: "matched",
                  label: "Matched / Rem (₹)",
                  headerClassName: "text-right",
                  cellClassName: "text-right num",
                  render: (l) => (
                    <span>
                      {formatPrice(l.matched_amount)} / {formatPrice(l.remaining_amount)}
                    </span>
                  ),
                },
                {
                  key: "status",
                  label: "Status",
                  render: (l) => <span className={`badge ${getReconBadgeClass(l.match_status)}`}>{l.match_status}</span>,
                },
                {
                  key: "links",
                  label: "Linked ERP Records",
                  render: (l) =>
                    l.matches?.length > 0 ? (
                      <div style={{ fontSize: "0.8rem" }}>
                        {l.matches.map((m) => (
                          <div key={m.match_id}>
                            <strong>{m.document_number}</strong> ({m.erp_source_type}) — {formatCurrency(m.matched_amount)} [{m.match_method}]
                          </div>
                        ))}
                      </div>
                    ) : (
                      <span style={{ color: "var(--text-muted)" }}>—</span>
                    ),
                },
                ...(canReconcile
                  ? [
                      {
                        key: "actions",
                        label: "Actions",
                        render: (l) => (
                          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                            {(l.match_status === "UNMATCHED" || l.match_status === "PARTIAL") && (
                              <button
                                type="button"
                                className="btn btn-primary btn-sm"
                                onClick={() => openMatchModal(l)}
                              >
                                <Link2 size={13} /> Match
                              </button>
                            )}
                            {l.matches?.length > 0 && (
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                onClick={() => setConfirmAction({ type: "unmatch", line: l })}
                              >
                                <Unlink size={13} /> Unmatch
                              </button>
                            )}
                            {l.match_status === "UNMATCHED" && (
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                onClick={() => setConfirmAction({ type: "ignore", line: l })}
                              >
                                Ignore
                              </button>
                            )}
                          </div>
                        ),
                      },
                    ]
                  : []),
              ]}
              rows={brs.lines || []}
              rowKey={(l) => l.id}
              loading={loading}
              emptyMessage="No imported statement lines match the selected filter."
            />
          </div>

          {/* Unmatched ERP Entries & Import Batches */}
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(360px, 1fr))", gap: 16 }}>
            <div className="card">
              <div className="card-header">
                <h2 className="card-title">Unmatched ERP Book Entries ({brs.unmatched_erp_entries?.length || 0})</h2>
              </div>
              <DataTable
                columns={[
                  { key: "dt", label: "Date", cellClassName: "num", render: (e) => e.transaction_date },
                  {
                    key: "doc",
                    label: "Document / Ref",
                    render: (e) => (
                      <div>
                        <strong>{e.document_number}</strong>
                        <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                          {e.erp_source_type} | {e.party_or_description}
                        </div>
                      </div>
                    ),
                  },
                  {
                    key: "dir",
                    label: "Flow",
                    render: (e) => (
                      <span className={`badge ${e.direction === "INFLOW" ? "badge-success" : "badge-warn"}`}>
                        {e.direction}
                      </span>
                    ),
                  },
                  {
                    key: "avail",
                    label: "Unmatched (₹)",
                    headerClassName: "text-right",
                    cellClassName: "text-right num",
                    render: (e) => <strong>{formatPrice(e.available_amount)}</strong>,
                  },
                ]}
                rows={brs.unmatched_erp_entries || []}
                rowKey={(e) => `${e.erp_source_type}:${e.erp_source_id}`}
                loading={loading}
                emptyMessage="All ERP bank entries up to this date are reconciled."
              />
            </div>

            <div className="card">
              <div className="card-header">
                <h2 className="card-title">Statement Import Batches ({brs.imports?.length || 0})</h2>
              </div>
              <DataTable
                columns={[
                  { key: "batch", label: "Batch", cellClassName: "num", render: (i) => <strong>{i.import_batch_number}</strong> },
                  {
                    key: "file",
                    label: "File",
                    render: (i) => (
                      <div>
                        <div>{i.file_name}</div>
                        <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                          {i.statement_from_date || "?"} to {i.statement_to_date || "?"}
                        </div>
                      </div>
                    ),
                  },
                  {
                    key: "counts",
                    label: "Rows (Imp / Dup)",
                    cellClassName: "num",
                    render: (i) => `${i.imported_rows} / ${i.duplicate_rows}`,
                  },
                  { key: "by", label: "Imported By", render: (i) => i.imported_by_name },
                ]}
                rows={brs.imports || []}
                rowKey={(i) => i.id}
                loading={loading}
                emptyMessage="No statement batches imported yet for this bank account."
              />
            </div>
          </div>
        </>
      )}

      {/* Manual Reconciliation Match Modal */}
      {matchLine && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 820 }}>
            <div className="modal-header">
              <h3>Match Statement Line #{matchLine.line_number}</h3>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setMatchLine(null)}>
                <X size={16} />
              </button>
            </div>

            <form onSubmit={handleSubmitMatch}>
              <div className="modal-body">
                <div
                  style={{
                    background: "var(--bg-muted, #F3F6F9)",
                    border: "1px solid var(--border-color, #D5DDE5)",
                    borderRadius: 6,
                    padding: "10px 12px",
                    marginBottom: 14,
                    fontSize: "0.86rem",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
                    <span>
                      <strong>Date:</strong> {matchLine.transaction_date} | <strong>Direction:</strong> {matchLine.direction}
                    </span>
                    <span>
                      <strong>Line Amount:</strong> {formatCurrency(matchLine.net_amount)} |{" "}
                      <strong>Remaining to Match:</strong> {formatCurrency(matchLine.remaining_amount)}
                    </span>
                  </div>
                  <div style={{ marginTop: 4 }}>
                    <strong>Description:</strong> {matchLine.description}
                    {matchLine.reference_number ? ` | Ref: ${matchLine.reference_number}` : ""}
                    {matchLine.upi_utr ? ` | UTR: ${matchLine.upi_utr}` : ""}
                  </div>
                </div>

                {loadingCandidates ? (
                  <div className="empty-state">Loading matching ERP candidates...</div>
                ) : candidates.length === 0 ? (
                  <div className="empty-state">No open {matchLine.direction} ERP candidates found for this account.</div>
                ) : (
                  <div className="table-wrap" style={{ maxHeight: 320, overflowY: "auto" }}>
                    <table className="erp-table">
                      <thead>
                        <tr>
                          <th>Pick</th>
                          <th>Score</th>
                          <th>Date</th>
                          <th>Document / Type</th>
                          <th>Party / Details</th>
                          <th className="text-right">Avail (₹)</th>
                          <th className="text-right">Match Amt (₹)</th>
                        </tr>
                      </thead>
                      <tbody>
                        {candidates.map((cand) => {
                          const key = `${cand.erp_source_type}:${cand.erp_source_id}`;
                          const picked = selectedAllocs[key];
                          return (
                            <tr key={key}>
                              <td>
                                <input
                                  type="checkbox"
                                  checked={Boolean(picked)}
                                  onChange={() => toggleCandidate(cand)}
                                />
                              </td>
                              <td className="num">
                                <span className={`badge ${cand.score >= 70 ? "badge-success" : "badge-neutral"}`}>
                                  {cand.score}
                                </span>
                              </td>
                              <td className="num">{cand.transaction_date}</td>
                              <td>
                                <strong>{cand.document_number}</strong>
                                <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                                  {cand.erp_source_type}
                                  {cand.reference_number ? ` | ${cand.reference_number}` : ""}
                                </div>
                                {!cand.is_posted_in_book && (
                                  <span className="badge badge-warn">Unverified UPI</span>
                                )}
                              </td>
                              <td>{cand.party_or_description}</td>
                              <td className="text-right num">{formatPrice(cand.available_amount)}</td>
                              <td className="text-right">
                                {picked ? (
                                  <input
                                    type="number"
                                    step="0.01"
                                    min="0.01"
                                    max={cand.available_amount}
                                    className="input num"
                                    value={picked.amount}
                                    onChange={(e) => updateAllocAmount(key, e.target.value)}
                                    style={{ width: 105, textAlign: "right" }}
                                  />
                                ) : (
                                  "—"
                                )}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}

                <div className="field" style={{ marginTop: 12 }}>
                  <label>Reconciliation Notes (optional)</label>
                  <input
                    className="input"
                    type="text"
                    maxLength={255}
                    placeholder="e.g. Partial settlement or combined batch reference"
                    value={matchNotes}
                    onChange={(e) => setMatchNotes(e.target.value)}
                  />
                </div>
              </div>

              <div className="modal-footer" style={{ justifyContent: "space-between" }}>
                <div style={{ fontSize: "0.86rem" }}>
                  <strong>Selected Total:</strong> {formatCurrency(selectedTotal)} / Remaining{" "}
                  {formatCurrency(matchLine.remaining_amount)}
                </div>
                <div style={{ display: "flex", gap: 8 }}>
                  <button type="button" className="btn btn-secondary" onClick={() => setMatchLine(null)}>
                    Cancel
                  </button>
                  <button
                    type="submit"
                    className="btn btn-primary"
                    disabled={submittingMatch || selectedTotal <= 0}
                  >
                    {submittingMatch ? "Matching..." : "Confirm Match"}
                  </button>
                </div>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Unmatch / Ignore Confirm Dialog */}
      <ConfirmDialog
        isOpen={Boolean(confirmAction)}
        title={confirmAction?.type === "unmatch" ? "Unmatch Statement Line" : "Ignore Statement Line"}
        message={
          confirmAction?.type === "unmatch"
            ? `Unmatch bank statement line #${confirmAction?.line?.line_number} (${confirmAction?.line?.description}) from linked ERP entries?`
            : `Mark statement line #${confirmAction?.line?.line_number} (${confirmAction?.line?.description}) as IGNORED? Only authorized users should ignore non-ERP bank items.`
        }
        confirmLabel={confirmAction?.type === "unmatch" ? "Unmatch" : "Mark Ignored"}
        confirmVariant="danger"
        requireReason={true}
        reasonLabel="Audit Reason"
        busy={confirmBusy}
        onCancel={() => setConfirmAction(null)}
        onConfirm={handleConfirmDialog}
      />
    </div>
  );
}
