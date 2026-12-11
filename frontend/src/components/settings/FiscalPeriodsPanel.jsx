import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CalendarRange,
  CheckCircle2,
  Lock,
  Plus,
  RefreshCw,
  ShieldAlert,
  Unlock,
  X,
} from "lucide-react";
import { apiRequest } from "../../api/client";
import { useAuth } from "../../context/AuthContext";
import { hasAuthPermission } from "../../utils/authHelpers";
import { formatPrice, formatQuantity } from "../../utils/formatters";
import {
  buildIndianFiscalYearPreset,
  formatFiscalAuditAction,
  getDefaultIndianFiscalYearStart,
  getFiscalStatusBadge,
  validateFiscalYearForm,
} from "../../utils/fiscalHelpers";

function formatDateTime(val) {
  if (!val) return "-";
  const d = new Date(val);
  return Number.isNaN(d.getTime()) ? String(val) : d.toLocaleString();
}

export default function FiscalPeriodsPanel() {
  const { user } = useAuth();
  const canManage = hasAuthPermission(user, "fiscal:manage");
  const canClose = hasAuthPermission(user, "fiscal:close");
  const canReopen = hasAuthPermission(user, "fiscal:reopen");

  const [fiscalYears, setFiscalYears] = useState([]);
  const [selectedFyId, setSelectedFyId] = useState("");
  const [auditLogs, setAuditLogs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState("");
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");

  // Create FY modal state
  const [createOpen, setCreateOpen] = useState(false);
  const defaultStartYear = getDefaultIndianFiscalYearStart();
  const defaultPreset = buildIndianFiscalYearPreset(defaultStartYear);
  const [createForm, setCreateForm] = useState({
    mode: "indian",
    indian_start_year: String(defaultStartYear),
    name: defaultPreset?.name || "",
    code: defaultPreset?.code || "",
    start_date: defaultPreset?.start_date || "",
    end_date: defaultPreset?.end_date || "",
    status: "UPCOMING",
    generate_monthly_periods: true,
  });

  // Period close validation modal state
  const [closePeriodChecks, setClosePeriodChecks] = useState(null);
  const [closeNotes, setCloseNotes] = useState("");
  const [closeConfirmed, setCloseConfirmed] = useState(false);

  // Reopen period modal state
  const [reopenTarget, setReopenTarget] = useState(null);
  const [reopenReason, setReopenReason] = useState("");
  const [reopenConfirmed, setReopenConfirmed] = useState(false);

  // Year-end closing modal state
  const [yearEndPreview, setYearEndPreview] = useState(null);
  const [yearEndEquityId, setYearEndEquityId] = useState("");
  const [yearEndNextFyId, setYearEndNextFyId] = useState("");
  const [yearEndNotes, setYearEndNotes] = useState("");
  const [yearEndConfirmed, setYearEndConfirmed] = useState(false);

  // Opening / Closing snapshot viewer modal
  const [snapshotView, setSnapshotView] = useState(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [fys, logs] = await Promise.all([
        apiRequest("/api/fiscal-years"),
        apiRequest("/api/fiscal-years/audit-logs", { params: { limit: 40 } }),
      ]);
      const list = Array.isArray(fys) ? fys : [];
      setFiscalYears(list);
      setAuditLogs(Array.isArray(logs) ? logs : []);
      setSelectedFyId((prev) => {
        if (prev && list.some((item) => item.id === prev)) return prev;
        const active = list.find((item) => item.status === "ACTIVE" || item.status === "OPEN");
        return active?.id || list[0]?.id || "";
      });
    } catch (err) {
      setError(err?.message || "Failed to load financial years and accounting periods.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const selectedFy = fiscalYears.find((fy) => fy.id === selectedFyId) || null;
  const hasActiveFy = fiscalYears.some((fy) => fy.status === "ACTIVE");

  function openCreateModal() {
    const sy = getDefaultIndianFiscalYearStart();
    const preset = buildIndianFiscalYearPreset(sy);
    setCreateForm({
      mode: "indian",
      indian_start_year: String(sy),
      name: preset?.name || "",
      code: preset?.code || "",
      start_date: preset?.start_date || "",
      end_date: preset?.end_date || "",
      status: hasActiveFy ? "UPCOMING" : "ACTIVE",
      generate_monthly_periods: true,
    });
    setCreateOpen(true);
  }

  function handleIndianYearChange(val) {
    const preset = buildIndianFiscalYearPreset(val);
    setCreateForm((f) => ({
      ...f,
      indian_start_year: val,
      name: preset ? preset.name : f.name,
      code: preset ? preset.code : f.code,
      start_date: preset ? preset.start_date : f.start_date,
      end_date: preset ? preset.end_date : f.end_date,
    }));
  }

  async function handleCreateFiscalYear(e) {
    e.preventDefault();
    const validationError = validateFiscalYearForm(createForm);
    if (validationError) {
      setError(validationError);
      return;
    }
    setBusyAction("create-fy");
    setError("");
    setSuccessMsg("");
    try {
      const body =
        createForm.mode === "indian"
          ? {
              indian_start_year: Number(createForm.indian_start_year),
              name: createForm.name.trim() || null,
              code: createForm.code.trim() || null,
              status: createForm.status,
              generate_monthly_periods: createForm.generate_monthly_periods,
            }
          : {
              start_date: createForm.start_date,
              end_date: createForm.end_date,
              name: createForm.name.trim() || null,
              code: createForm.code.trim() || null,
              status: createForm.status,
              generate_monthly_periods: createForm.generate_monthly_periods,
            };
      const created = await apiRequest("/api/fiscal-years", { method: "POST", body });
      setCreateOpen(false);
      setSelectedFyId(created.id);
      setSuccessMsg(`Created financial year '${created.name}' (${created.status}) with ${created.total_periods_count} period(s).`);
      await loadData();
    } catch (err) {
      setError(err?.message || "Failed to create financial year.");
    } finally {
      setBusyAction("");
    }
  }

  async function handleActivateFy(fy) {
    if (!canManage || busyAction) return;
    setBusyAction(`activate-${fy.id}`);
    setError("");
    setSuccessMsg("");
    try {
      const res = await apiRequest(`/api/fiscal-years/${fy.id}/activate`, { method: "POST" });
      setSuccessMsg(`Financial year '${res.name}' is now ACTIVE.`);
      await loadData();
    } catch (err) {
      setError(err?.message || "Could not activate financial year.");
    } finally {
      setBusyAction("");
    }
  }

  async function handleGeneratePeriods(fy) {
    if (!canManage || busyAction) return;
    setBusyAction(`gen-${fy.id}`);
    setError("");
    setSuccessMsg("");
    try {
      const res = await apiRequest(`/api/fiscal-years/${fy.id}/generate-periods`, { method: "POST" });
      setSuccessMsg(`Generated ${res.total_periods_count} monthly periods for '${res.name}'.`);
      await loadData();
    } catch (err) {
      setError(err?.message || "Could not generate monthly periods.");
    } finally {
      setBusyAction("");
    }
  }

  async function openClosePeriodModal(period) {
    setBusyAction(`check-${period.id}`);
    setError("");
    try {
      const validation = await apiRequest(`/api/fiscal-years/periods/${period.id}/close-checks`);
      setClosePeriodChecks(validation);
      setCloseNotes("");
      setCloseConfirmed(false);
    } catch (err) {
      setError(err?.message || "Failed to evaluate period closing checks.");
    } finally {
      setBusyAction("");
    }
  }

  async function handleConfirmClosePeriod(e) {
    e.preventDefault();
    if (!closePeriodChecks || !closeConfirmed) return;
    const pid = closePeriodChecks.period.id;
    setBusyAction(`close-period-${pid}`);
    setError("");
    setSuccessMsg("");
    try {
      const closed = await apiRequest(`/api/fiscal-years/periods/${pid}/close`, {
        method: "POST",
        body: { confirm: true, notes: closeNotes.trim() || null },
      });
      setClosePeriodChecks(null);
      setSuccessMsg(`Accounting period '${closed.name}' closed successfully.`);
      await loadData();
    } catch (err) {
      setError(err?.message || "Failed to close accounting period.");
    } finally {
      setBusyAction("");
    }
  }

  function openReopenModal(period) {
    setReopenTarget(period);
    setReopenReason("");
    setReopenConfirmed(false);
    setError("");
  }

  async function handleConfirmReopenPeriod(e) {
    e.preventDefault();
    if (!reopenTarget || !reopenConfirmed) return;
    if (reopenReason.trim().length < 5) {
      setError("Please provide a reopening reason (minimum 5 characters).");
      return;
    }
    setBusyAction(`reopen-${reopenTarget.id}`);
    setError("");
    setSuccessMsg("");
    try {
      const reopened = await apiRequest(`/api/fiscal-years/periods/${reopenTarget.id}/reopen`, {
        method: "POST",
        body: { confirm: true, reason: reopenReason.trim() },
      });
      setReopenTarget(null);
      setSuccessMsg(`Accounting period '${reopened.name}' reopened and audited.`);
      await loadData();
    } catch (err) {
      setError(err?.message || "Failed to reopen accounting period.");
    } finally {
      setBusyAction("");
    }
  }

  async function openYearEndModal(fy) {
    setBusyAction(`ye-preview-${fy.id}`);
    setError("");
    try {
      const prev = await apiRequest(`/api/fiscal-years/${fy.id}/year-end-preview`);
      setYearEndPreview(prev);
      setYearEndEquityId(prev.recommended_equity_account_id || "");
      setYearEndNextFyId(prev.next_fiscal_year_id || "");
      setYearEndNotes("");
      setYearEndConfirmed(false);
    } catch (err) {
      setError(err?.message || "Failed to load year-end closing preview.");
    } finally {
      setBusyAction("");
    }
  }

  async function handleEquityAccountChange(newAccId) {
    setYearEndEquityId(newAccId);
    if (!yearEndPreview) return;
    try {
      const prev = await apiRequest(`/api/fiscal-years/${yearEndPreview.fiscal_year_id}/year-end-preview`, {
        params: { equity_account_id: newAccId || undefined },
      });
      setYearEndPreview(prev);
    } catch (err) {
      setError(err?.message || "Failed to refresh equity preview.");
    }
  }

  async function handleConfirmYearEndClose(e) {
    e.preventDefault();
    if (!yearEndPreview || !yearEndConfirmed) return;
    setBusyAction(`ye-close-${yearEndPreview.fiscal_year_id}`);
    setError("");
    setSuccessMsg("");
    try {
      const closedFy = await apiRequest(`/api/fiscal-years/${yearEndPreview.fiscal_year_id}/close`, {
        method: "POST",
        body: {
          confirm: true,
          equity_account_id: yearEndEquityId || null,
          notes: yearEndNotes.trim() || null,
          activate_next_fiscal_year_id: yearEndNextFyId || null,
        },
      });
      setYearEndPreview(null);
      setSuccessMsg(
        `Financial year '${closedFy.name}' closed successfully` +
          (closedFy.closing_journal_number ? ` (Closing Journal: ${closedFy.closing_journal_number}).` : ".")
      );
      await loadData();
    } catch (err) {
      setError(err?.message || "Failed to finalize financial year closing.");
    } finally {
      setBusyAction("");
    }
  }

  const upcomingNextYears = fiscalYears.filter(
    (fy) => yearEndPreview && fy.start_date > yearEndPreview.end_date && fy.status === "UPCOMING"
  );

  return (
    <div style={{ display: "grid", gap: "1rem" }}>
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

      {/* 1. Financial Years Table */}
      <div className="card">
        <div className="card-header">
          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
            <CalendarRange size={17} style={{ color: "var(--accent-primary)" }} />
            <h2 className="card-title">Financial Years</h2>
          </div>
          <div style={{ display: "flex", gap: "0.5rem" }}>
            <button type="button" className="btn btn-secondary btn-sm" onClick={loadData} disabled={loading}>
              <RefreshCw size={14} /> Refresh
            </button>
            {canManage && (
              <button type="button" className="btn btn-primary btn-sm" onClick={openCreateModal}>
                <Plus size={14} /> New Financial Year
              </button>
            )}
          </div>
        </div>

        <div className="table-wrap">
          <table className="erp-table">
            <thead>
              <tr>
                <th>Financial Year</th>
                <th>Start – End Date</th>
                <th>Periods</th>
                <th>Status</th>
                <th>Year-End Closing</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {loading && (
                <tr>
                  <td colSpan={6} style={{ textAlign: "center", padding: "1.5rem", color: "var(--text-muted)" }}>
                    Loading financial years...
                  </td>
                </tr>
              )}
              {!loading && fiscalYears.length === 0 && (
                <tr>
                  <td colSpan={6} style={{ textAlign: "center", padding: "1.5rem", color: "var(--text-muted)" }}>
                    No financial years configured yet. Create an Indian Financial Year (1 April – 31 March) or custom period range to enforce monthly period locking.
                  </td>
                </tr>
              )}
              {!loading &&
                fiscalYears.map((fy) => {
                  const isSelected = fy.id === selectedFyId;
                  return (
                    <tr
                      key={fy.id}
                      style={isSelected ? { backgroundColor: "#EEF4FB" } : undefined}
                    >
                      <td>
                        <div style={{ fontWeight: 600 }}>{fy.name}</div>
                        <div className="text-muted" style={{ fontSize: "0.78rem" }}>
                          {fy.code || "-"}
                        </div>
                      </td>
                      <td className="mono">
                        {fy.start_date} to {fy.end_date}
                      </td>
                      <td>
                        <span>{fy.open_periods_count} Open</span>
                        {" / "}
                        <span className="text-muted">{fy.closed_periods_count} Closed</span>
                      </td>
                      <td>
                        <span className={`badge ${getFiscalStatusBadge(fy.status)}`}>{fy.status}</span>
                      </td>
                      <td>
                        {fy.status === "CLOSED" ? (
                          <div style={{ fontSize: "0.82rem" }}>
                            <div>
                              <strong>Net P&amp;L:</strong> Rs. {formatPrice(fy.closing_net_profit_loss ?? 0)}
                            </div>
                            <div className="text-muted">
                              {fy.closing_journal_number ? `JE: ${fy.closing_journal_number}` : "Archived"}
                            </div>
                          </div>
                        ) : (
                          <span className="text-muted">Not closed</span>
                        )}
                      </td>
                      <td>
                        <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                          <button
                            type="button"
                            className={`btn btn-sm ${isSelected ? "btn-primary" : "btn-secondary"}`}
                            onClick={() => setSelectedFyId(fy.id)}
                          >
                            Periods ({fy.total_periods_count})
                          </button>
                          {canManage && fy.total_periods_count === 0 && fy.status !== "CLOSED" && (
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() => handleGeneratePeriods(fy)}
                              disabled={Boolean(busyAction)}
                            >
                              Generate Monthly Periods
                            </button>
                          )}
                          {canManage && (fy.status === "UPCOMING" || fy.status === "OPEN") && (
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() => handleActivateFy(fy)}
                              disabled={Boolean(busyAction)}
                            >
                              Activate
                            </button>
                          )}
                          {canClose && fy.status !== "CLOSED" && (
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() => openYearEndModal(fy)}
                              disabled={Boolean(busyAction)}
                            >
                              Year-End Close
                            </button>
                          )}
                          {(fy.opening_snapshot || fy.closing_snapshot) && (
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() => setSnapshotView(fy)}
                            >
                              Carry-Forward
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
            </tbody>
          </table>
        </div>
      </div>

      {/* 2. Monthly Accounting Periods for Selected FY */}
      {selectedFy && (
        <div className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">
                Monthly Accounting Periods — {selectedFy.name}
              </h2>
              <div className="text-muted" style={{ fontSize: "0.82rem" }}>
                Closed periods strictly block posting of invoices, supplier bills, expenses, journals, stock adjustments, payments, and returns.
              </div>
            </div>
            <span className={`badge ${getFiscalStatusBadge(selectedFy.status)}`}>
              {selectedFy.status}
            </span>
          </div>

          <div className="table-wrap">
            <table className="erp-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Period Name</th>
                  <th>Start Date</th>
                  <th>End Date</th>
                  <th>Status</th>
                  <th>Closed By / Timestamp</th>
                  <th>Last Reopened / Notes</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {selectedFy.periods.length === 0 && (
                  <tr>
                    <td colSpan={8} style={{ textAlign: "center", padding: "1.2rem", color: "var(--text-muted)" }}>
                      No monthly periods found for {selectedFy.name}.
                    </td>
                  </tr>
                )}
                {selectedFy.periods.map((p, idx) => (
                  <tr key={p.id}>
                    <td>{p.period_number ?? idx + 1}</td>
                    <td style={{ fontWeight: 600 }}>{p.name}</td>
                    <td className="mono">{p.start_date}</td>
                    <td className="mono">{p.end_date}</td>
                    <td>
                      <span className={`badge ${getFiscalStatusBadge(p.status)}`}>{p.status}</span>
                    </td>
                    <td>
                      {p.closed_at ? (
                        <div style={{ fontSize: "0.82rem" }}>
                          <div>{p.closed_by_name || "-"}</div>
                          <div className="text-muted">{formatDateTime(p.closed_at)}</div>
                        </div>
                      ) : (
                        <span className="text-muted">-</span>
                      )}
                    </td>
                    <td style={{ fontSize: "0.82rem", maxWidth: 260 }}>
                      {p.reopening_reason ? (
                        <div>
                          <div>
                            <strong>Reopened:</strong> {p.reopening_reason}
                          </div>
                          <div className="text-muted">
                            {p.reopened_by_name || "-"} ({formatDateTime(p.reopened_at)})
                          </div>
                        </div>
                      ) : p.closing_notes ? (
                        <span>{p.closing_notes}</span>
                      ) : Array.isArray(p.closing_warnings) && p.closing_warnings.length > 0 ? (
                        <span className="text-muted">{p.closing_warnings.length} closing warning(s)</span>
                      ) : (
                        <span className="text-muted">-</span>
                      )}
                    </td>
                    <td>
                      <div style={{ display: "flex", gap: "0.4rem" }}>
                        {p.status === "OPEN" && selectedFy.status !== "CLOSED" && (
                          <button
                            type="button"
                            className="btn btn-primary btn-sm"
                            onClick={() => openClosePeriodModal(p)}
                            disabled={!canClose || Boolean(busyAction)}
                            title={canClose ? "Validate and close period" : "Requires fiscal:close permission"}
                          >
                            <Lock size={13} /> Close Period
                          </button>
                        )}
                        {p.status === "CLOSED" && selectedFy.status !== "CLOSED" && canReopen && (
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => openReopenModal(p)}
                            disabled={Boolean(busyAction)}
                          >
                            <Unlock size={13} /> Reopen
                          </button>
                        )}
                        {selectedFy.status === "CLOSED" && (
                          <span className="text-muted" style={{ fontSize: "0.8rem" }}>
                            Year Locked
                          </span>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* 3. Audit Trail */}
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Fiscal Year &amp; Period Audit History</h2>
        </div>
        <div className="table-wrap">
          <table className="erp-table">
            <thead>
              <tr>
                <th>Timestamp</th>
                <th>Action</th>
                <th>User</th>
                <th>Details</th>
              </tr>
            </thead>
            <tbody>
              {auditLogs.length === 0 && (
                <tr>
                  <td colSpan={4} style={{ textAlign: "center", padding: "1.2rem", color: "var(--text-muted)" }}>
                    No fiscal or accounting period audit events recorded yet.
                  </td>
                </tr>
              )}
              {auditLogs.map((log) => {
                const info = log.after_data || {};
                const summary =
                  info.reopening_reason ||
                  info.closing_notes ||
                  (info.period_name ? `${info.fiscal_year_name || ""} / ${info.period_name}` : info.name) ||
                  log.entity_type;
                return (
                  <tr key={log.id}>
                    <td className="mono" style={{ fontSize: "0.8rem" }}>
                      {formatDateTime(log.created_at)}
                    </td>
                    <td>
                      <span className="badge badge-info">{formatFiscalAuditAction(log.action)}</span>
                    </td>
                    <td>{log.actor_name || "System"}</td>
                    <td style={{ fontSize: "0.84rem" }}>{summary}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* Modal: Create Financial Year */}
      {createOpen && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 540 }}>
            <div className="modal-header">
              <h3>Create Financial Year</h3>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setCreateOpen(false)}>
                <X size={16} />
              </button>
            </div>
            <form onSubmit={handleCreateFiscalYear} className="modal-body">
              <div className="field">
                <label>Calendar Type</label>
                <div style={{ display: "flex", gap: "0.5rem" }}>
                  <button
                    type="button"
                    className={`btn btn-sm ${createForm.mode === "indian" ? "btn-primary" : "btn-secondary"}`}
                    onClick={() => setCreateForm((f) => ({ ...f, mode: "indian" }))}
                  >
                    Indian FY (1 April – 31 March)
                  </button>
                  <button
                    type="button"
                    className={`btn btn-sm ${createForm.mode === "custom" ? "btn-primary" : "btn-secondary"}`}
                    onClick={() => setCreateForm((f) => ({ ...f, mode: "custom" }))}
                  >
                    Custom Dates
                  </button>
                </div>
              </div>

              {createForm.mode === "indian" ? (
                <div className="form-grid-2">
                  <div className="field">
                    <label>Start Year *</label>
                    <input
                      type="number"
                      className="input"
                      min={2000}
                      max={2100}
                      value={createForm.indian_start_year}
                      onChange={(e) => handleIndianYearChange(e.target.value)}
                      required
                    />
                  </div>
                  <div className="field">
                    <label>Period Window</label>
                    <input
                      className="input"
                      value={`${createForm.start_date} to ${createForm.end_date}`}
                      disabled
                    />
                  </div>
                </div>
              ) : (
                <div className="form-grid-2">
                  <div className="field">
                    <label>Start Date *</label>
                    <input
                      type="date"
                      className="input"
                      value={createForm.start_date}
                      onChange={(e) => setCreateForm((f) => ({ ...f, start_date: e.target.value }))}
                      required
                    />
                  </div>
                  <div className="field">
                    <label>End Date *</label>
                    <input
                      type="date"
                      className="input"
                      value={createForm.end_date}
                      onChange={(e) => setCreateForm((f) => ({ ...f, end_date: e.target.value }))}
                      required
                    />
                  </div>
                </div>
              )}

              <div className="form-grid-2">
                <div className="field">
                  <label>Financial Year Label</label>
                  <input
                    className="input"
                    value={createForm.name}
                    onChange={(e) => setCreateForm((f) => ({ ...f, name: e.target.value }))}
                    placeholder="e.g. FY 2026-27"
                  />
                </div>
                <div className="field">
                  <label>Short Code</label>
                  <input
                    className="input"
                    value={createForm.code}
                    onChange={(e) => setCreateForm((f) => ({ ...f, code: e.target.value }))}
                    placeholder="e.g. FY2026-27"
                  />
                </div>
              </div>

              <div className="form-grid-2">
                <div className="field">
                  <label>Initial Status</label>
                  <select
                    className="input"
                    value={createForm.status}
                    onChange={(e) => setCreateForm((f) => ({ ...f, status: e.target.value }))}
                  >
                    {!hasActiveFy && <option value="ACTIVE">ACTIVE (Current Open Year)</option>}
                    <option value="UPCOMING">UPCOMING (Inactive until activated)</option>
                  </select>
                </div>
                <div className="field" style={{ justifyContent: "flex-end" }}>
                  <label style={{ display: "flex", alignItems: "center", gap: "0.45rem", cursor: "pointer" }}>
                    <input
                      type="checkbox"
                      checked={createForm.generate_monthly_periods}
                      onChange={(e) =>
                        setCreateForm((f) => ({ ...f, generate_monthly_periods: e.target.checked }))
                      }
                    />
                    Auto-generate monthly accounting periods
                  </label>
                </div>
              </div>

              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setCreateOpen(false)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={busyAction === "create-fy"}>
                  {busyAction === "create-fy" ? "Creating..." : "Create Financial Year"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Modal: Close Accounting Period Pre-Flight Checklist */}
      {closePeriodChecks && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 640 }}>
            <div className="modal-header">
              <h3>Close Accounting Period — {closePeriodChecks.period.name}</h3>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setClosePeriodChecks(null)}
              >
                <X size={16} />
              </button>
            </div>
            <form onSubmit={handleConfirmClosePeriod} className="modal-body">
              <div style={{ fontSize: "0.86rem", color: "var(--text-muted)" }}>
                Window: <strong className="mono">{closePeriodChecks.period.start_date}</strong> to{" "}
                <strong className="mono">{closePeriodChecks.period.end_date}</strong> ({closePeriodChecks.fiscal_year_name})
              </div>

              {closePeriodChecks.blocking_count > 0 && (
                <div className="alert alert-error">
                  <ShieldAlert size={16} />
                  <span>
                    {closePeriodChecks.blocking_count} critical validation issue(s) block closing this period. Resolve them before closing.
                  </span>
                </div>
              )}
              {closePeriodChecks.blocking_count === 0 && closePeriodChecks.warning_count > 0 && (
                <div className="alert" style={{ background: "#FEF3C7", color: "#92400E", border: "1px solid #F59E0B" }}>
                  <AlertCircle size={16} />
                  <span>{closePeriodChecks.warning_count} review warning(s) flagged. Closing will log these warnings.</span>
                </div>
              )}

              <div className="table-wrap">
                <table className="erp-table">
                  <thead>
                    <tr>
                      <th>Validation</th>
                      <th>Result</th>
                      <th>Detail</th>
                    </tr>
                  </thead>
                  <tbody>
                    {closePeriodChecks.checks.map((chk) => (
                      <tr key={chk.code}>
                        <td style={{ fontWeight: 600 }}>{chk.title}</td>
                        <td>
                          {chk.passed ? (
                            <span className="badge badge-success">PASS</span>
                          ) : chk.is_blocking ? (
                            <span className="badge badge-danger">BLOCKED</span>
                          ) : (
                            <span className="badge badge-warn">WARNING</span>
                          )}
                        </td>
                        <td style={{ fontSize: "0.84rem" }}>{chk.detail}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="field">
                <label>Closing Notes (Optional)</label>
                <input
                  className="input"
                  value={closeNotes}
                  onChange={(e) => setCloseNotes(e.target.value)}
                  placeholder="Month-end reconciliation sign-off note"
                />
              </div>

              <label style={{ display: "flex", alignItems: "center", gap: "0.5rem", fontSize: "0.88rem" }}>
                <input
                  type="checkbox"
                  checked={closeConfirmed}
                  onChange={(e) => setCloseConfirmed(e.target.checked)}
                  disabled={!closePeriodChecks.can_close}
                />
                I confirm this accounting period should be closed and locked against new postings.
              </label>

              <div className="modal-footer">
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => setClosePeriodChecks(null)}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={!closePeriodChecks.can_close || !closeConfirmed || Boolean(busyAction)}
                >
                  <Lock size={14} /> Close Period
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Modal: Controlled Period Reopening */}
      {reopenTarget && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 480 }}>
            <div className="modal-header">
              <h3>Reopen Closed Period — {reopenTarget.name}</h3>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setReopenTarget(null)}>
                <X size={16} />
              </button>
            </div>
            <form onSubmit={handleConfirmReopenPeriod} className="modal-body">
              <p style={{ margin: 0, fontSize: "0.88rem", color: "var(--text-primary)" }}>
                Reopening allows authorized adjustments inside {reopenTarget.name}. Historical posted transactions will remain untouched; all actions are permanently audited.
              </p>
              <div className="field">
                <label>Mandatory Reopening Reason *</label>
                <textarea
                  className="input"
                  rows={3}
                  value={reopenReason}
                  onChange={(e) => setReopenReason(e.target.value)}
                  placeholder="Explain why this closed period must be reopened (min 5 characters)"
                  required
                />
              </div>
              <label style={{ display: "flex", alignItems: "center", gap: "0.5rem", fontSize: "0.86rem" }}>
                <input
                  type="checkbox"
                  checked={reopenConfirmed}
                  onChange={(e) => setReopenConfirmed(e.target.checked)}
                />
                I confirm authorized reopening of {reopenTarget.name}.
              </label>
              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setReopenTarget(null)}>
                  Cancel
                </button>
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={!reopenConfirmed || reopenReason.trim().length < 5 || Boolean(busyAction)}
                >
                  <Unlock size={14} /> Reopen Period
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Modal: Year-End Closing */}
      {yearEndPreview && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 700 }}>
            <div className="modal-header">
              <h3>Year-End Closing — {yearEndPreview.fiscal_year_name}</h3>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setYearEndPreview(null)}>
                <X size={16} />
              </button>
            </div>
            <form onSubmit={handleConfirmYearEndClose} className="modal-body">
              {yearEndPreview.blockers.length > 0 && (
                <div className="alert alert-error">
                  <ShieldAlert size={16} />
                  <div>
                    {yearEndPreview.blockers.map((b, i) => (
                      <div key={i}>{b}</div>
                    ))}
                  </div>
                </div>
              )}

              <div className="form-grid-2">
                <div className="card" style={{ padding: "0.75rem" }}>
                  <div className="text-muted" style={{ fontSize: "0.78rem" }}>Trial Balance Verification</div>
                  <div style={{ fontWeight: 600, marginTop: "0.2rem" }}>
                    DR Rs. {formatPrice(yearEndPreview.trial_balance_debit)} | CR Rs. {formatPrice(yearEndPreview.trial_balance_credit)}
                  </div>
                  <div style={{ marginTop: "0.25rem" }}>
                    <span className={`badge ${yearEndPreview.trial_balance_balanced ? "badge-success" : "badge-danger"}`}>
                      {yearEndPreview.trial_balance_balanced ? "Trial Balance Matched" : "Out of Balance"}
                    </span>
                  </div>
                </div>
                <div className="card" style={{ padding: "0.75rem" }}>
                  <div className="text-muted" style={{ fontSize: "0.78rem" }}>Financial Year Income Summary</div>
                  <div style={{ fontSize: "0.86rem", marginTop: "0.2rem" }}>
                    Revenue: Rs. {formatPrice(yearEndPreview.total_revenue)} | Expenses: Rs. {formatPrice(yearEndPreview.total_expenses)}
                  </div>
                  <div style={{ fontWeight: 700, marginTop: "0.2rem" }}>
                    Net {Number(yearEndPreview.net_profit_loss) >= 0 ? "Profit" : "Loss"}: Rs. {formatPrice(Math.abs(Number(yearEndPreview.net_profit_loss)))}
                  </div>
                </div>
              </div>

              <div className="card" style={{ padding: "0.75rem", background: "#F8FAFC" }}>
                <div style={{ fontWeight: 600, fontSize: "0.86rem", marginBottom: "0.35rem" }}>
                  Carry-Forward Opening Balances Summary (As of {yearEndPreview.end_date})
                </div>
                <div style={{ fontSize: "0.84rem", display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.35rem" }}>
                  <div>Assets Total: Rs. {formatPrice(yearEndPreview.assets_total)}</div>
                  <div>Liabilities + Equity: Rs. {formatPrice(Number(yearEndPreview.liabilities_total) + Number(yearEndPreview.equity_total_after_close))}</div>
                  <div>Customer AR Carry-Forward: Rs. {formatPrice(yearEndPreview.ar_subledger_total)}</div>
                  <div>Supplier AP Carry-Forward: Rs. {formatPrice(yearEndPreview.ap_subledger_total)}</div>
                  <div>Inventory Qty: {formatQuantity(yearEndPreview.inventory_qty_total)}</div>
                  <div>Inventory Value (WAC): Rs. {formatPrice(yearEndPreview.inventory_valuation_total)}</div>
                </div>
              </div>

              <div className="form-grid-2">
                <div className="field">
                  <label>Transfer Profit/Loss To Equity Account</label>
                  <select
                    className="input"
                    value={yearEndEquityId}
                    onChange={(e) => handleEquityAccountChange(e.target.value)}
                  >
                    {yearEndPreview.equity_accounts.map((acc) => (
                      <option key={acc.id} value={acc.id}>
                        {acc.label}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label>Activate Next Financial Year (Optional)</label>
                  <select
                    className="input"
                    value={yearEndNextFyId}
                    onChange={(e) => setYearEndNextFyId(e.target.value)}
                  >
                    <option value="">Do not auto-activate next year</option>
                    {upcomingNextYears.map((ny) => (
                      <option key={ny.id} value={ny.id}>
                        {ny.name} ({ny.start_date} to {ny.end_date})
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="field">
                <label>Closing Remarks</label>
                <input
                  className="input"
                  value={yearEndNotes}
                  onChange={(e) => setYearEndNotes(e.target.value)}
                  placeholder="Annual accounts closing confirmation note"
                />
              </div>

              <label style={{ display: "flex", alignItems: "center", gap: "0.5rem", fontSize: "0.86rem" }}>
                <input
                  type="checkbox"
                  checked={yearEndConfirmed}
                  onChange={(e) => setYearEndConfirmed(e.target.checked)}
                  disabled={!yearEndPreview.can_close}
                />
                I confirm closing {yearEndPreview.fiscal_year_name}, posting the net profit/loss transfer journal, and locking all periods.
              </label>

              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setYearEndPreview(null)}>
                  Cancel
                </button>
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={!yearEndPreview.can_close || !yearEndConfirmed || Boolean(busyAction)}
                >
                  <Lock size={14} /> Finalize Year-End Closing
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Modal: Opening & Closing Snapshot Viewer */}
      {snapshotView && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 680 }}>
            <div className="modal-header">
              <h3>Carry-Forward Balances — {snapshotView.name}</h3>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setSnapshotView(null)}>
                <X size={16} />
              </button>
            </div>
            <div className="modal-body">
              {snapshotView.opening_snapshot && (
                <div>
                  <h4 style={{ margin: "0 0 0.4rem", fontSize: "0.92rem" }}>
                    Opening Balances (Carried forward from {snapshotView.opening_snapshot.carried_forward_from_fy_name})
                  </h4>
                  <div style={{ fontSize: "0.84rem", marginBottom: "0.5rem" }}>
                    Assets: Rs. {formatPrice(snapshotView.opening_snapshot.assets_total)} | Liabilities: Rs. {formatPrice(snapshotView.opening_snapshot.liabilities_total)} | Equity: Rs. {formatPrice(snapshotView.opening_snapshot.equity_total)} | Customer AR: Rs. {formatPrice(snapshotView.opening_snapshot.ar_subledger_total)} | Supplier AP: Rs. {formatPrice(snapshotView.opening_snapshot.ap_subledger_total)} | Inventory: Rs. {formatPrice(snapshotView.opening_snapshot.inventory_valuation_total)}
                  </div>
                  <div className="table-wrap">
                    <table className="erp-table">
                      <thead>
                        <tr>
                          <th>Code</th>
                          <th>Account</th>
                          <th>Type</th>
                          <th style={{ textAlign: "right" }}>Opening Balance</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(snapshotView.opening_snapshot.balance_sheet_accounts || []).map((a) => (
                          <tr key={a.account_id}>
                            <td className="mono">{a.account_code}</td>
                            <td>{a.account_name}</td>
                            <td>{a.account_type}</td>
                            <td style={{ textAlign: "right" }}>Rs. {formatPrice(a.balance)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {snapshotView.closing_snapshot && (
                <div>
                  <h4 style={{ margin: "0.5rem 0 0.4rem", fontSize: "0.92rem" }}>
                    Closing Snapshot (As of {snapshotView.end_date})
                  </h4>
                  <div style={{ fontSize: "0.84rem", marginBottom: "0.5rem" }}>
                    Revenue: Rs. {formatPrice(snapshotView.closing_snapshot.total_revenue)} | Expenses: Rs. {formatPrice(snapshotView.closing_snapshot.total_expenses)} | Net Profit/Loss: Rs. {formatPrice(snapshotView.closing_snapshot.net_profit_loss)}
                  </div>
                  <div className="table-wrap">
                    <table className="erp-table">
                      <thead>
                        <tr>
                          <th>Code</th>
                          <th>Account</th>
                          <th>Type</th>
                          <th style={{ textAlign: "right" }}>Closing Balance</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(snapshotView.closing_snapshot.balance_sheet_accounts || []).map((a) => (
                          <tr key={a.account_id}>
                            <td className="mono">{a.account_code}</td>
                            <td>{a.account_name}</td>
                            <td>{a.account_type}</td>
                            <td style={{ textAlign: "right" }}>Rs. {formatPrice(a.balance)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setSnapshotView(null)}>
                  Close
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
