import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Database,
  HardDriveDownload,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { apiRequest } from "../../api/client";
import ConfirmDialog from "../ConfirmDialog";
import DataTable from "../DataTable";

function formatBytes(bytes) {
  const num = Number(bytes || 0);
  if (!Number.isFinite(num) || num <= 0) return "0 B";
  if (num < 1024) return `${num} B`;
  if (num < 1024 * 1024) return `${(num / 1024).toFixed(1)} KB`;
  return `${(num / (1024 * 1024)).toFixed(2)} MB`;
}

function formatDateTime(val) {
  if (!val) return "Never";
  const dt = new Date(val);
  return Number.isNaN(dt.getTime()) ? String(val) : dt.toLocaleString();
}

const STATUS_BADGE = {
  VERIFIED: "badge-success",
  COMPLETED: "badge-info",
  RUNNING: "badge-warn",
  FAILED: "badge-danger",
  DELETED_BY_RETENTION: "badge-neutral",
};

export default function BackupRecoveryPanel({ canManage = false }) {
  const [overview, setOverview] = useState(null);
  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState("");
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");
  const [page, setPage] = useState(1);

  const [backupType, setBackupType] = useState("MANUAL");
  const [backupNotes, setBackupNotes] = useState("");

  const [confirmCleanupOpen, setConfirmCleanupOpen] = useState(false);
  const [sandboxTarget, setSandboxTarget] = useState(null);
  const [restoreReport, setRestoreReport] = useState(null);

  const loadOverview = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await apiRequest("/api/backups", {
        params: { page, page_size: 15 },
      });
      setOverview(res);
    } catch (err) {
      setError(err?.message || "Unable to load database backup status.");
    } finally {
      setLoading(false);
    }
  }, [page]);

  useEffect(() => {
    loadOverview();
  }, [loadOverview]);

  async function handleRunBackup() {
    if (!canManage || busyAction) return;
    setBusyAction("backup");
    setError("");
    setSuccessMsg("");
    try {
      const res = await apiRequest("/api/backups", {
        method: "POST",
        body: {
          backup_type: backupType,
          notes: backupNotes.trim() || null,
        },
      });
      setBackupNotes("");
      setSuccessMsg(
        `Created & verified ${res.backup_type} backup '${res.file_name}' (${formatBytes(res.file_size_bytes)}).`
      );
      await loadOverview();
    } catch (err) {
      setError(err?.message || "Database backup failed.");
      await loadOverview();
    } finally {
      setBusyAction("");
    }
  }

  async function handleVerifyIntegrity(row) {
    if (!canManage || busyAction) return;
    setBusyAction(`verify-${row.id}`);
    setError("");
    setSuccessMsg("");
    try {
      const res = await apiRequest(`/api/backups/${row.id}/verify`, { method: "POST" });
      setSuccessMsg(
        `Verified '${res.file_name}' checksum & archive TOC (${res.verification_summary?.toc_entry_count ?? 0} entries).`
      );
      await loadOverview();
    } catch (err) {
      setError(err?.message || "Backup integrity verification failed.");
    } finally {
      setBusyAction("");
    }
  }

  async function handleSandboxRestore() {
    if (!sandboxTarget || !canManage || busyAction) return;
    const targetRow = sandboxTarget;
    setSandboxTarget(null);
    setBusyAction(`restore-${targetRow.id}`);
    setError("");
    setSuccessMsg("");
    setRestoreReport(null);
    try {
      const res = await apiRequest(`/api/backups/${targetRow.id}/verify-restore`, {
        method: "POST",
        body: { confirm_sandbox_restore: true },
      });
      setRestoreReport(res);
      setSuccessMsg(res.message);
      await loadOverview();
    } catch (err) {
      setError(err?.message || "Sandbox restoration check failed.");
    } finally {
      setBusyAction("");
    }
  }

  async function handleRetentionCleanup() {
    setConfirmCleanupOpen(false);
    if (!canManage || busyAction) return;
    setBusyAction("cleanup");
    setError("");
    setSuccessMsg("");
    try {
      const res = await apiRequest("/api/backups/retention/cleanup", { method: "POST" });
      setSuccessMsg(res.message);
      await loadOverview();
    } catch (err) {
      setError(err?.message || "Retention cleanup failed.");
    } finally {
      setBusyAction("");
    }
  }

  const lastOk = overview?.last_successful_backup;
  const lastAttempt = overview?.last_attempt;
  const sched = overview?.schedule;

  return (
    <div style={{ display: "grid", gap: 16 }}>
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

      <div className="kpi-grid-4">
        <div className="kpi-card">
          <div className="kpi-label">Last Successful Backup</div>
          <div className="kpi-value" style={{ fontSize: "1.02rem" }}>
            {loading ? "—" : lastOk ? formatDateTime(lastOk.completed_at || lastOk.started_at) : "None recorded"}
          </div>
          <div className="kpi-sub num">
            {lastOk ? `${lastOk.backup_type} · ${formatBytes(lastOk.file_size_bytes)}` : "Trigger initial backup below"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">Last Attempt Status</div>
          <div className="kpi-value" style={{ fontSize: "1.05rem" }}>
            {loading ? (
              "—"
            ) : lastAttempt ? (
              <span className={`badge ${STATUS_BADGE[lastAttempt.status] || "badge-neutral"}`}>
                {lastAttempt.status}
              </span>
            ) : (
              "No attempts"
            )}
          </div>
          <div className="kpi-sub">
            {lastAttempt ? formatDateTime(lastAttempt.started_at) : "Awaiting first backup"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">Environment &amp; Encryption</div>
          <div className="kpi-value" style={{ fontSize: "1.02rem" }}>
            {sched ? `${sched.environment.toUpperCase()} (${sched.pg_client_mode})` : "—"}
          </div>
          <div className="kpi-sub">
            {sched?.encryption_configured
              ? "AES-256-CTR + HMAC-SHA256 Ready"
              : sched?.encryption_required
                ? "Encryption Key Required"
                : "Local Unencrypted (Set BACKUP_ENCRYPTION_KEY for AES)"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">Schedule &amp; Retention</div>
          <div className="kpi-value" style={{ fontSize: "1.02rem" }}>
            {sched ? (sched.schedule_enabled ? sched.schedule_cron : "Manual / External Cron") : "—"}
          </div>
          <div className="kpi-sub num">
            {sched
              ? `Keep ${sched.retention_daily}d · ${sched.retention_weekly}w · ${sched.retention_monthly}m`
              : "Loading policy..."}
          </div>
        </div>
      </div>

      {canManage && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <Database size={16} />
              Manual Backup &amp; Retention Controls
            </h2>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={loading || !!busyAction}
                onClick={() => setConfirmCleanupOpen(true)}
              >
                <Trash2 size={14} /> Apply Retention Cleanup
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={loading || !!busyAction}
                onClick={loadOverview}
              >
                <RefreshCw size={14} /> Refresh
              </button>
            </div>
          </div>

          <div className="modal-body" style={{ paddingTop: 12 }}>
            <div className="form-grid-3" style={{ alignItems: "end" }}>
              <div className="field">
                <label htmlFor="bkp-type">Backup Type</label>
                <select
                  id="bkp-type"
                  className="select"
                  value={backupType}
                  onChange={(e) => setBackupType(e.target.value)}
                >
                  <option value="MANUAL">Manual Backup</option>
                  <option value="PRE_MIGRATION">Pre-Migration / Pre-Release</option>
                  <option value="DAILY">Daily Tier</option>
                  <option value="WEEKLY">Weekly Tier</option>
                  <option value="MONTHLY">Monthly Tier</option>
                </select>
              </div>
              <div className="field">
                <label htmlFor="bkp-notes">Backup Note (Optional)</label>
                <input
                  id="bkp-notes"
                  className="input"
                  value={backupNotes}
                  onChange={(e) => setBackupNotes(e.target.value)}
                  placeholder="e.g. Before month-end close or Alembic migration"
                />
              </div>
              <div className="field">
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={loading || !!busyAction}
                  onClick={handleRunBackup}
                  style={{ width: "100%", justifyContent: "center" }}
                >
                  {busyAction === "backup" ? (
                    <>
                      <Loader2 size={15} className="spin" /> Running pg_dump...
                    </>
                  ) : (
                    <>
                      <HardDriveDownload size={15} /> Create Backup Now
                    </>
                  )}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {restoreReport && (
        <div className="card" style={{ borderColor: "#A7F3D0", background: "#ECFDF5" }}>
          <div className="card-header">
            <h2 className="card-title" style={{ color: "#065F46", display: "flex", alignItems: "center", gap: 8 }}>
              <ShieldCheck size={16} />
              Isolated Sandbox Restore Verification Passed ({restoreReport.file_name})
            </h2>
          </div>
          <div style={{ padding: "0 16px 14px", fontSize: "0.84rem", display: "grid", gap: 6 }}>
            <div>
              Target DB: <strong className="num">{restoreReport.target_database}</strong> (ephemeral DB dropped cleanly after check) ·
              Alembic Revision: <strong className="num">{restoreReport.alembic_revision}</strong> (
              {restoreReport.alembic_compatible ? "Compatible" : "Mismatch"})
            </div>
            <div>
              GL Balanced: <strong>{restoreReport.gl_balanced ? "YES" : "NO"}</strong> (DR ₹{restoreReport.gl_total_debit} / CR ₹
              {restoreReport.gl_total_credit}) · Negative Stock Count:{" "}
              <strong>{restoreReport.negative_stock_count}</strong>
            </div>
            <div className="num" style={{ color: "var(--text-secondary)" }}>
              Restored Counts — Products: {restoreReport.table_counts?.products ?? 0}, Suppliers:{" "}
              {restoreReport.table_counts?.suppliers ?? 0}, Customers: {restoreReport.table_counts?.customers ?? 0}, POs:{" "}
              {restoreReport.table_counts?.purchase_orders ?? 0}, GRNs: {restoreReport.table_counts?.goods_receipt_notes ?? 0}, Invoices:{" "}
              {restoreReport.table_counts?.sales_invoices ?? 0}, Expenses: {restoreReport.table_counts?.expenses ?? 0}, Journals:{" "}
              {restoreReport.table_counts?.journal_entries ?? 0}, Users: {restoreReport.table_counts?.users ?? 0}
            </div>
          </div>
        </div>
      )}

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Backup History ({overview?.total || 0})</h2>
          <span className="num" style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>
            Target: {sched?.database_identifier || "—"}
          </span>
        </div>
        <DataTable
          columns={[
            {
              key: "started_at",
              label: "Timestamp",
              cellClassName: "num",
              render: (r) => formatDateTime(r.started_at),
            },
            {
              key: "type",
              label: "Type / Tier",
              render: (r) => (
                <div>
                  <strong>{r.backup_type}</strong>
                  {r.notes && (
                    <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>{r.notes}</div>
                  )}
                </div>
              ),
            },
            {
              key: "file",
              label: "Backup Archive",
              cellClassName: "num",
              render: (r) => (
                <div>
                  <div>{r.file_name}</div>
                  <div style={{ fontSize: "0.73rem", color: "var(--text-muted)" }}>
                    {r.is_encrypted ? `Encrypted (${r.encryption_algorithm})` : "Unencrypted Custom Dump"}
                  </div>
                </div>
              ),
            },
            {
              key: "size",
              label: "Size",
              headerClassName: "text-right",
              cellClassName: "text-right num",
              render: (r) => formatBytes(r.file_size_bytes),
            },
            {
              key: "alembic",
              label: "Schema & Integrity",
              render: (r) => (
                <div style={{ fontSize: "0.78rem" }}>
                  <div className="num">Alembic: {r.alembic_revision || "—"}</div>
                  <div>{r.integrity_verified ? "Verified (SHA-256 + TOC)" : r.error_message || "Unverified"}</div>
                </div>
              ),
            },
            {
              key: "status",
              label: "Status",
              render: (r) => (
                <span className={`badge ${STATUS_BADGE[r.status] || "badge-neutral"}`}>{r.status}</span>
              ),
            },
            {
              key: "actions",
              label: "Actions",
              headerClassName: "text-center",
              cellClassName: "text-center",
              render: (r) =>
                canManage && r.status !== "DELETED_BY_RETENTION" && r.file_exists_on_disk ? (
                  <div className="table-actions-cell">
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={!!busyAction}
                      onClick={() => handleVerifyIntegrity(r)}
                      title="Verify SHA-256 checksum, decryption HMAC, and pg_restore TOC"
                    >
                      Verify
                    </button>
                    {sched?.sandbox_restore_available && r.status !== "FAILED" && (
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        disabled={!!busyAction}
                        onClick={() => setSandboxTarget(r)}
                        title="Restore into an isolated test DB and verify GL/stock invariants"
                      >
                        {busyAction === `restore-${r.id}` ? "Testing..." : "Test Restore"}
                      </button>
                    )}
                  </div>
                ) : (
                  <span style={{ color: "var(--text-muted)", fontSize: "0.78rem" }}>—</span>
                ),
            },
          ]}
          rows={overview?.items || []}
          rowKey={(r) => r.id}
          loading={loading}
          emptyMessage="No database backups recorded for this environment yet."
        />
      </div>

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Controlled Recovery Policy &amp; Environment Notes</h2>
        </div>
        <div style={{ padding: "12px 16px", display: "grid", gap: 8, fontSize: "0.84rem" }}>
          <div>
            <strong>Supabase Plan Status:</strong> Plan <code>{sched?.supabase_plan || "free"}</code> · PITR{" "}
            <strong>{sched?.supabase_pitr_enabled ? "Enabled (Configured)" : "Not Enabled / Unverified"}</strong>
          </div>
          {(overview?.recovery_guidance || []).map((line) => (
            <div key={line} style={{ color: "var(--text-secondary)" }}>
              {line}
            </div>
          ))}
        </div>
      </div>

      <ConfirmDialog
        isOpen={confirmCleanupOpen}
        title="Apply Backup Retention Cleanup"
        message="This will remove only expired backup files beyond configured daily, weekly, monthly, and pre-migration retention counts while preserving the latest valid backup and active retain_until archives."
        confirmLabel="Run Cleanup"
        confirmVariant="primary"
        busy={busyAction === "cleanup"}
        onCancel={() => setConfirmCleanupOpen(false)}
        onConfirm={handleRetentionCleanup}
      />

      <ConfirmDialog
        isOpen={Boolean(sandboxTarget)}
        title="Verify Backup in Isolated Test Database"
        message={`This non-destructive check will restore '${sandboxTarget?.file_name || ""}' into a temporary isolated PostgreSQL database (never modifying your active database), verify Alembic head, double-entry GL balance, and zero-negative stock invariants, and then remove the temporary DB.`}
        confirmLabel="Run Sandbox Restore Check"
        confirmVariant="primary"
        busy={Boolean(busyAction && busyAction.startsWith("restore-"))}
        onCancel={() => setSandboxTarget(null)}
        onConfirm={handleSandboxRestore}
      />
    </div>
  );
}
