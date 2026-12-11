import { useCallback, useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, RefreshCw, ShieldCheck } from "lucide-react";
import { apiRequest } from "../../api/client";
import DataTable from "../DataTable";
import { getSettingsValidationBadge } from "../../utils/authHelpers";

function formatDate(val) {
  if (!val) return "—";
  const dt = new Date(val);
  return Number.isNaN(dt.getTime()) ? String(val) : dt.toLocaleString();
}

export default function ConfigurationChecklistPanel({ refreshKey = 0 }) {
  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const loadValidation = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await apiRequest("/api/billing/shop-settings/validation");
      setReport(res);
    } catch (err) {
      setError(err?.message || "Unable to validate application configuration.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadValidation();
  }, [loadValidation, refreshKey]);

  const rows = report?.items || [];

  return (
    <div className="card" style={{ marginTop: 16 }}>
      <div className="card-header">
        <div>
          <h3 className="card-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <ShieldCheck size={17} /> Configuration Status Checklist
          </h3>
          <p style={{ margin: "2px 0 0", fontSize: "0.8rem", color: "var(--text-muted)" }}>
            Centralized verification for Shop Identity, Invoice Sequence, GST, Financial Year, Payment Modes, and Accounting Mappings
          </p>
        </div>
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={loadValidation}
          disabled={loading}
        >
          <RefreshCw size={14} className={loading ? "spin" : ""} /> Re-validate
        </button>
      </div>

      {error && (
        <div className="alert alert-error" style={{ margin: "12px 16px 0" }}>
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      {report && (
        <div
          style={{
            padding: "12px 16px",
            display: "flex",
            flexWrap: "wrap",
            gap: 12,
            alignItems: "center",
            borderBottom: "1px solid var(--border-subtle)",
            background: "#f8fafc",
          }}
        >
          <span className={`badge ${getSettingsValidationBadge(report.overall_status)}`}>
            Overall: {report.overall_status}
          </span>
          <span className={`badge ${report.can_post_transactions ? "badge-success" : "badge-danger"}`}>
            {report.can_post_transactions ? (
              <>
                <CheckCircle2 size={12} style={{ marginRight: 4, verticalAlign: "middle" }} />
                Transaction Posting Enabled
              </>
            ) : (
              "Mandatory Posting Blocker Detected"
            )}
          </span>
          <span style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>
            Valid: <strong>{report.valid_count}</strong> · Requires verification:{" "}
            <strong>{report.requires_verification_count}</strong> · Missing:{" "}
            <strong>{report.missing_count}</strong> · Invalid:{" "}
            <strong>{report.invalid_count}</strong>
          </span>
        </div>
      )}

      <DataTable
        loading={loading && !report}
        loadingMessage="Validating shop, invoice, and financial settings..."
        emptyMessage="No configuration items returned."
        rowKey={(row) => row.key}
        rows={rows}
        columns={[
          {
            key: "item",
            label: "Configuration Item",
            render: (row) => (
              <div>
                <strong>{row.item}</strong>
                <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>{row.category}</div>
              </div>
            ),
          },
          {
            key: "status",
            label: "Current Status",
            render: (row) => (
              <span className={`badge ${getSettingsValidationBadge(row.status)}`}>{row.status}</span>
            ),
          },
          {
            key: "message",
            label: "Validation Message",
            render: (row) => row.message,
          },
          {
            key: "updated",
            label: "Last Updated Date",
            cellClassName: "num",
            render: (row) => formatDate(row.last_updated_at),
          },
        ]}
      />
    </div>
  );
}
