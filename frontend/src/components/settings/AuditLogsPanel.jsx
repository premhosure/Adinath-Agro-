import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  ArrowDownUp,
  Eye,
  RefreshCw,
  Search,
  ShieldCheck,
  X,
} from "lucide-react";
import { apiRequest } from "../../api/client";
import DataTable from "../DataTable";
import {
  buildAuditQueryParams,
  formatAuditSnapshot,
  getAuditStatusBadge,
} from "../../utils/auditHelpers";

function formatDateTime(val) {
  if (!val) return "-";
  const d = new Date(val);
  return Number.isNaN(d.getTime()) ? String(val) : d.toLocaleString();
}

const DEFAULT_FILTERS = {
  dateFrom: "",
  dateTo: "",
  userId: "",
  module: "",
  action: "",
  reference: "",
  search: "",
  sortBy: "created_at",
  sortDir: "desc",
  page: 1,
  pageSize: 25,
};

export default function AuditLogsPanel() {
  const [filters, setFilters] = useState(DEFAULT_FILTERS);
  const [draftInputs, setDraftInputs] = useState({
    dateFrom: "",
    dateTo: "",
    userId: "",
    module: "",
    action: "",
    reference: "",
    search: "",
  });

  const [meta, setMeta] = useState({ modules: [], actions: [], users: [] });
  const [rows, setRows] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const [detailLoading, setDetailLoading] = useState(false);
  const [selectedDetail, setSelectedDetail] = useState(null);

  useEffect(() => {
    let active = true;
    apiRequest("/api/audit-logs/filters")
      .then((res) => {
        if (!active || !res) return;
        setMeta({
          modules: Array.isArray(res.modules) ? res.modules : [],
          actions: Array.isArray(res.actions) ? res.actions : [],
          users: Array.isArray(res.users) ? res.users : [],
        });
      })
      .catch(() => {
        // Primary log fetch will surface any authorization or network issue.
      });
    return () => {
      active = false;
    };
  }, []);

  const loadLogs = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await apiRequest("/api/audit-logs", {
        params: buildAuditQueryParams(filters),
      });
      setRows(Array.isArray(res?.items) ? res.items : []);
      setTotal(Number(res?.total || 0));
    } catch (err) {
      setError(err?.message || "Unable to load immutable audit logs.");
      setRows([]);
      setTotal(0);
    } finally {
      setLoading(false);
    }
  }, [filters]);

  useEffect(() => {
    loadLogs();
  }, [loadLogs]);

  function handleApplyFilters(e) {
    e.preventDefault();
    setFilters((prev) => ({
      ...prev,
      ...draftInputs,
      page: 1,
    }));
  }

  function handleResetFilters() {
    setDraftInputs({
      dateFrom: "",
      dateTo: "",
      userId: "",
      module: "",
      action: "",
      reference: "",
      search: "",
    });
    setFilters(DEFAULT_FILTERS);
  }

  function handleToggleSort(field) {
    setFilters((prev) => {
      const nextDir =
        prev.sortBy === field ? (prev.sortDir === "desc" ? "asc" : "desc") : "desc";
      return { ...prev, sortBy: field, sortDir: nextDir, page: 1 };
    });
  }

  async function handleOpenDetail(row) {
    setDetailLoading(true);
    setError("");
    try {
      const detail = await apiRequest(`/api/audit-logs/${row.id}`);
      setSelectedDetail(detail);
    } catch (err) {
      setError(err?.message || "Failed to load audit entry details.");
    } finally {
      setDetailLoading(false);
    }
  }

  const columns = [
    {
      key: "created_at",
      label: "Date & Time",
      render: (r) => (
        <span className="mono" style={{ fontSize: "0.8rem", whiteSpace: "nowrap" }}>
          {formatDateTime(r.created_at)}
        </span>
      ),
    },
    {
      key: "user_name",
      label: "User",
      render: (r) => <span style={{ fontWeight: 500 }}>{r.user_name}</span>,
    },
    {
      key: "action",
      label: "Action Performed",
      render: (r) => (
        <div>
          <div style={{ fontWeight: 600, fontSize: "0.84rem" }}>{r.action_label}</div>
          <div className="mono text-muted" style={{ fontSize: "0.74rem" }}>
            {r.action}
          </div>
        </div>
      ),
    },
    {
      key: "module",
      label: "Module",
      render: (r) => (
        <span className="badge badge-info" style={{ whiteSpace: "nowrap" }}>
          {r.module_label}
        </span>
      ),
    },
    {
      key: "reference_id",
      label: "Record / Ref ID",
      render: (r) => (
        <div>
          <div className="mono" style={{ fontWeight: 600, fontSize: "0.82rem" }}>
            {r.reference_id}
          </div>
          <div className="text-muted" style={{ fontSize: "0.72rem" }}>
            {r.entity_type}
          </div>
        </div>
      ),
    },
    {
      key: "description",
      label: "Description",
      render: (r) => (
        <span style={{ fontSize: "0.83rem", color: "var(--text-primary)" }}>{r.description}</span>
      ),
    },
    {
      key: "status",
      label: "Status",
      render: (r) => (
        <span className={`badge ${getAuditStatusBadge(r.status)}`}>{r.status}</span>
      ),
    },
    {
      key: "actions",
      label: "Details",
      render: (r) => (
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={() => handleOpenDetail(r)}
          disabled={detailLoading}
        >
          <Eye size={13} /> Details
        </button>
      ),
    },
  ];

  return (
    <div style={{ display: "grid", gap: "1rem" }}>
      {error && (
        <div className="alert alert-error">
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      <div className="card">
        <div className="card-header">
          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
            <ShieldCheck size={17} style={{ color: "var(--accent-primary)" }} />
            <div>
              <h2 className="card-title">Global Audit Log Viewer</h2>
              <div className="text-muted" style={{ fontSize: "0.8rem" }}>
                Append-only immutable audit trail across authentication, inventory, purchasing, billing, expenses, accounting, and settings.
              </div>
            </div>
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
            <label style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>Rows:</label>
            <select
              className="input"
              style={{ width: 78, padding: "0.28rem 0.45rem" }}
              value={filters.pageSize}
              onChange={(e) =>
                setFilters((prev) => ({
                  ...prev,
                  pageSize: Number(e.target.value),
                  page: 1,
                }))
              }
            >
              <option value={15}>15</option>
              <option value={25}>25</option>
              <option value={50}>50</option>
              <option value={100}>100</option>
            </select>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={loadLogs}
              disabled={loading}
            >
              <RefreshCw size={14} /> Refresh
            </button>
          </div>
        </div>

        {/* Filter Bar */}
        <form
          onSubmit={handleApplyFilters}
          style={{
            padding: "0.85rem 1rem",
            borderBottom: "1px solid var(--border-subtle)",
            background: "#F8FAFC",
            display: "grid",
            gap: "0.65rem",
          }}
        >
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
              gap: "0.6rem",
            }}
          >
            <div className="field">
              <label>Date From</label>
              <input
                type="date"
                className="input"
                value={draftInputs.dateFrom}
                onChange={(e) => setDraftInputs((d) => ({ ...d, dateFrom: e.target.value }))}
              />
            </div>
            <div className="field">
              <label>Date To</label>
              <input
                type="date"
                className="input"
                value={draftInputs.dateTo}
                onChange={(e) => setDraftInputs((d) => ({ ...d, dateTo: e.target.value }))}
              />
            </div>
            <div className="field">
              <label>User</label>
              <select
                className="input"
                value={draftInputs.userId}
                onChange={(e) => setDraftInputs((d) => ({ ...d, userId: e.target.value }))}
              >
                <option value="">All Users</option>
                {meta.users.map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.name} ({u.username})
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>Module</label>
              <select
                className="input"
                value={draftInputs.module}
                onChange={(e) => setDraftInputs((d) => ({ ...d, module: e.target.value }))}
              >
                <option value="">All Modules</option>
                {meta.modules.map((m) => (
                  <option key={m.key} value={m.key}>
                    {m.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>Action Type</label>
              <select
                className="input"
                value={draftInputs.action}
                onChange={(e) => setDraftInputs((d) => ({ ...d, action: e.target.value }))}
              >
                <option value="">All Actions</option>
                {meta.actions.map((act) => (
                  <option key={act} value={act}>
                    {act}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>Record / Reference ID</label>
              <input
                className="input"
                placeholder="e.g. INV-0001 or UUID"
                value={draftInputs.reference}
                onChange={(e) => setDraftInputs((d) => ({ ...d, reference: e.target.value }))}
              />
            </div>
          </div>

          <div style={{ display: "flex", gap: "0.6rem", flexWrap: "wrap", alignItems: "center" }}>
            <div style={{ flex: "1 1 240px", position: "relative" }}>
              <input
                className="input"
                placeholder="Search actions, entities, references, or user..."
                value={draftInputs.search}
                onChange={(e) => setDraftInputs((d) => ({ ...d, search: e.target.value }))}
              />
            </div>
            <div style={{ display: "flex", gap: "0.4rem", alignItems: "center" }}>
              <span className="text-muted" style={{ fontSize: "0.78rem" }}>
                Sort:
              </span>
              {[
                ["created_at", "Date"],
                ["user_name", "User"],
                ["action", "Action"],
                ["entity_type", "Module"],
              ].map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  className={`btn btn-sm ${
                    filters.sortBy === key ? "btn-primary" : "btn-secondary"
                  }`}
                  onClick={() => handleToggleSort(key)}
                >
                  <ArrowDownUp size={12} /> {label}{" "}
                  {filters.sortBy === key ? (filters.sortDir === "desc" ? "↓" : "↑") : ""}
                </button>
              ))}
            </div>
            <button type="submit" className="btn btn-primary btn-sm">
              <Search size={13} /> Apply Filters
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={handleResetFilters}
            >
              Reset
            </button>
          </div>
        </form>

        <DataTable
          columns={columns}
          rows={rows}
          rowKey={(r) => r.id}
          loading={loading}
          loadingMessage="Loading audit records..."
          emptyMessage="No matching audit log records found."
          pagination={{
            page: filters.page,
            pageSize: filters.pageSize,
            total,
            onPageChange: (nextPage) => setFilters((prev) => ({ ...prev, page: nextPage })),
          }}
        />
      </div>

      {/* Immutable Audit Detail Modal */}
      {selectedDetail && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 740 }}>
            <div className="modal-header">
              <div>
                <h3 style={{ margin: 0 }}>{selectedDetail.action_label}</h3>
                <div className="mono text-muted" style={{ fontSize: "0.78rem" }}>
                  {selectedDetail.action} | {selectedDetail.module_label}
                </div>
              </div>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setSelectedDetail(null)}
              >
                <X size={16} />
              </button>
            </div>

            <div className="modal-body" style={{ display: "grid", gap: "0.9rem" }}>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))",
                  gap: "0.65rem",
                  background: "#F8FAFC",
                  padding: "0.75rem",
                  borderRadius: 6,
                  border: "1px solid var(--border-subtle)",
                  fontSize: "0.84rem",
                }}
              >
                <div>
                  <div className="text-muted">Timestamp</div>
                  <div className="mono">{formatDateTime(selectedDetail.created_at)}</div>
                </div>
                <div>
                  <div className="text-muted">Performed By</div>
                  <div style={{ fontWeight: 600 }}>{selectedDetail.user_name}</div>
                </div>
                <div>
                  <div className="text-muted">Status</div>
                  <div>
                    <span className={`badge ${getAuditStatusBadge(selectedDetail.status)}`}>
                      {selectedDetail.status}
                    </span>
                  </div>
                </div>
                <div>
                  <div className="text-muted">Record Reference</div>
                  <div className="mono">{selectedDetail.reference_id}</div>
                </div>
                <div>
                  <div className="text-muted">Entity Type &amp; UUID</div>
                  <div className="mono" style={{ fontSize: "0.76rem", wordBreak: "break-all" }}>
                    {selectedDetail.entity_type} / {selectedDetail.entity_id}
                  </div>
                </div>
                <div>
                  <div className="text-muted">IP / Correlation</div>
                  <div className="mono" style={{ fontSize: "0.76rem" }}>
                    {selectedDetail.ip_address || "-"}
                    {selectedDetail.correlation_id ? ` | ${selectedDetail.correlation_id}` : ""}
                  </div>
                </div>
              </div>

              <div style={{ fontSize: "0.86rem" }}>
                <strong>Summary:</strong> {selectedDetail.description}
              </div>

              <div className="form-grid-2">
                <div>
                  <div style={{ fontWeight: 600, fontSize: "0.82rem", marginBottom: "0.3rem" }}>
                    Before Values (Redacted)
                  </div>
                  <pre
                    className="mono"
                    style={{
                      margin: 0,
                      padding: "0.65rem",
                      background: "#F3F6F9",
                      border: "1px solid var(--border-subtle)",
                      borderRadius: 6,
                      fontSize: "0.76rem",
                      maxHeight: 240,
                      overflow: "auto",
                      whiteSpace: "pre-wrap",
                      wordBreak: "break-word",
                    }}
                  >
                    {formatAuditSnapshot(selectedDetail.before_data)}
                  </pre>
                </div>
                <div>
                  <div style={{ fontWeight: 600, fontSize: "0.82rem", marginBottom: "0.3rem" }}>
                    After Values (Redacted)
                  </div>
                  <pre
                    className="mono"
                    style={{
                      margin: 0,
                      padding: "0.65rem",
                      background: "#F3F6F9",
                      border: "1px solid var(--border-subtle)",
                      borderRadius: 6,
                      fontSize: "0.76rem",
                      maxHeight: 240,
                      overflow: "auto",
                      whiteSpace: "pre-wrap",
                      wordBreak: "break-word",
                    }}
                  >
                    {formatAuditSnapshot(selectedDetail.after_data)}
                  </pre>
                </div>
              </div>

              <div className="modal-footer" style={{ justifyContent: "space-between" }}>
                <span className="text-muted" style={{ fontSize: "0.78rem" }}>
                  Audit records are immutable and cannot be modified or deleted.
                </span>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => setSelectedDetail(null)}
                >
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
