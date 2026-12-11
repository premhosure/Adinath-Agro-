import { useCallback, useEffect, useState } from "react";
import { Activity, AlertCircle, RefreshCw } from "lucide-react";
import { apiRequest } from "../../api/client";
import DataTable from "../DataTable";
import { getSystemHealthStatusBadge } from "../../utils/authHelpers";

function formatTimestamp(val) {
  if (!val) return "—";
  const dt = new Date(val);
  return Number.isNaN(dt.getTime()) ? String(val) : dt.toLocaleString();
}

function formatUptime(secs) {
  const s = Number(secs || 0);
  if (!Number.isFinite(s) || s < 0) return "0s";
  const hrs = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (hrs > 0) return `${hrs}h ${mins}m`;
  if (mins > 0) return `${mins}m ${rem}s`;
  return `${rem}s`;
}

export default function SystemHealthPanel() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const loadHealth = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await apiRequest("/api/health/system");
      setData(res);
    } catch (err) {
      setError(err?.message || "Unable to fetch system health status.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadHealth();
  }, [loadHealth]);

  const rows = data?.components || [];

  return (
    <div style={{ display: "grid", gap: 16 }}>
      {error && (
        <div className="alert alert-error">
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      <div className="kpi-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))" }}>
        <div className="kpi-card">
          <span className="kpi-label">Overall Status</span>
          <div style={{ marginTop: 6 }}>
            <span className={`badge ${getSystemHealthStatusBadge(data?.overall_status)}`}>
              {data?.overall_status || (loading ? "Checking..." : "Unavailable")}
            </span>
          </div>
          <span className="kpi-sub">Uptime {formatUptime(data?.uptime_seconds)}</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Application Version</span>
          <strong className="kpi-value">{data?.application_version || "—"}</strong>
          <span className="kpi-sub">FastAPI Backend API</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Environment</span>
          <strong className="kpi-value" style={{ textTransform: "capitalize" }}>
            {data?.environment || "—"}
          </strong>
          <span className="kpi-sub">Isolated runtime profile</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Last Checked</span>
          <strong style={{ fontSize: "0.92rem", display: "block", marginTop: 6 }}>
            {formatTimestamp(data?.checked_at)}
          </strong>
          <span className="kpi-sub">On-demand check (no polling overhead)</span>
        </div>
      </div>

      <div className="card">
        <div className="card-header">
          <div>
            <h2 className="card-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <Activity size={17} /> System Health &amp; Component Monitoring
            </h2>
            <p style={{ margin: "2px 0 0", fontSize: "0.8rem", color: "var(--text-muted)" }}>
              Non-sensitive operational health across FastAPI, PostgreSQL pool, Alembic migrations, messaging adapters, and backups
            </p>
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={loadHealth}
            disabled={loading}
          >
            <RefreshCw size={14} className={loading ? "spin" : ""} /> Refresh
          </button>
        </div>

        <DataTable
          loading={loading && !data}
          loadingMessage="Checking ERP system health..."
          emptyMessage="No system health telemetry available."
          rowKey={(row) => row.component}
          rows={rows}
          columns={[
            {
              key: "component",
              label: "Component",
              render: (row) => (
                <div>
                  <strong>{row.component}</strong>
                  <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>{row.category}</div>
                </div>
              ),
            },
            {
              key: "status",
              label: "Current Status",
              render: (row) => (
                <span className={`badge ${getSystemHealthStatusBadge(row.status)}`}>{row.status}</span>
              ),
            },
            {
              key: "checked",
              label: "Last Checked Time",
              cellClassName: "num",
              render: (row) => formatTimestamp(row.last_checked_at),
            },
            {
              key: "details",
              label: "Details",
              render: (row) => row.details,
            },
          ]}
        />
      </div>
    </div>
  );
}
