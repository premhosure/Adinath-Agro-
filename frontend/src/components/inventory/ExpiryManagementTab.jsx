import { useCallback, useEffect, useState } from "react";
import { AlertCircle, Loader2, Search, ShieldAlert } from "lucide-react";
import { apiRequest } from "../../api/client";
import { formatPrice, formatQuantity } from "../../utils/formatters";

const EXPIRY_BADGES = {
  EXPIRED: "badge-danger",
  NEAR_EXPIRY: "badge-warn",
  VALID: "badge-success",
  NO_EXPIRY: "badge-neutral",
};

export default function ExpiryManagementTab({ onRequestWriteOff }) {
  const [withinDays, setWithinDays] = useState(30);
  const [statusFilter, setStatusFilter] = useState("all");
  const [includeEmpty, setIncludeEmpty] = useState(false);
  const [searchInput, setSearchInput] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [page, setPage] = useState(1);

  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const loadExpiry = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await apiRequest("/api/inventory/expiry", {
        params: {
          within_days: withinDays,
          status_filter: statusFilter,
          search: appliedSearch || undefined,
          include_empty: includeEmpty,
          page,
          page_size: 20,
        },
      });
      setData(res);
    } catch (err) {
      setError(err?.message || "Failed to load batch expiry tracking.");
    } finally {
      setLoading(false);
    }
  }, [withinDays, statusFilter, appliedSearch, includeEmpty, page]);

  useEffect(() => {
    loadExpiry();
  }, [loadExpiry]);

  const items = data?.items || [];
  const total = data?.total || 0;
  const totalPages = Math.max(1, Math.ceil(total / 20));

  return (
    <div style={{ display: "grid", gap: 14 }}>
      {data && (
        <div className="kpi-grid-4">
          <div className="kpi-card">
            <div className="kpi-label">Expired Batches</div>
            <div className="kpi-value num" style={{ color: data.expired_batches_count > 0 ? "#B91C1C" : "#123B63" }}>
              {data.expired_batches_count}
            </div>
            <div className="kpi-sub">Blocked from Billing sales delivery</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Expired Stock Value</div>
            <div className="kpi-value num" style={{ color: "#B91C1C" }}>
              ₹{formatPrice(data.expired_stock_value)}
            </div>
            <div className="kpi-sub">Valued at WAC prior to write-off</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Near-Expiry ({data.within_days}d)</div>
            <div className="kpi-value num" style={{ color: "#B45309" }}>
              {data.near_expiry_batches_count}
            </div>
            <div className="kpi-sub">Batches expiring within {data.within_days} days</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Near-Expiry Value</div>
            <div className="kpi-value num">₹{formatPrice(data.near_expiry_stock_value)}</div>
            <div className="kpi-sub">Prioritized first under FEFO delivery</div>
          </div>
        </div>
      )}

      <div
        style={{
          fontSize: "0.82rem",
          background: "#F8FAFC",
          border: "1px solid var(--border-subtle)",
          borderRadius: "var(--radius-sm)",
          padding: "9px 12px",
          display: "flex",
          alignItems: "center",
          gap: 8,
        }}
      >
        <ShieldAlert size={16} color="#B45309" />
        <span>
          <strong>Expiry Protection:</strong> Expired batches cannot be delivered on sales invoices in Billing. Use{" "}
          <strong>Write Off</strong> to submit a two-person Stock Adjustment removing expired stock safely.
        </span>
      </div>

      <div className="filter-bar">
        <div className="filter-search">
          <div className="input-icon-wrap">
            <Search size={15} className="input-icon-left" />
            <input
              type="search"
              className="input input-with-icon"
              placeholder="Search batch number, SKU, or product..."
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
          <option value="all">All Batches</option>
          <option value="expired">Expired Only</option>
          <option value="near_expiry">Near Expiry Only</option>
          <option value="expiring">Expired + Near Expiry</option>
          <option value="valid">Valid Stock Only</option>
        </select>

        <select
          className="select filter-select"
          value={withinDays}
          onChange={(e) => {
            setWithinDays(Number(e.target.value));
            setPage(1);
          }}
        >
          <option value={15}>Within 15 Days</option>
          <option value={30}>Within 30 Days</option>
          <option value={60}>Within 60 Days</option>
          <option value={90}>Within 90 Days</option>
        </select>

        <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: "0.82rem", cursor: "pointer" }}>
          <input
            type="checkbox"
            checked={includeEmpty}
            onChange={(e) => {
              setIncludeEmpty(e.target.checked);
              setPage(1);
            }}
          />
          Show Zero-Balance Batches
        </label>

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

      {error && (
        <div className="alert alert-error">
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      <div className="card">
        <div className="table-wrap">
          {loading ? (
            <div className="empty-state">
              <span className="loading-inline">
                <Loader2 size={16} className="spin" />
                Loading batch expiry register...
              </span>
            </div>
          ) : items.length === 0 ? (
            <div className="empty-state">No batches found matching the current expiry filters.</div>
          ) : (
            <table className="erp-table">
              <thead>
                <tr>
                  <th>Batch No.</th>
                  <th>Product</th>
                  <th>Expiry Date</th>
                  <th>Days Left</th>
                  <th>Status</th>
                  <th className="text-right">On Hand</th>
                  <th className="text-right">Quarantined</th>
                  <th className="text-right">WAC Value (₹)</th>
                  <th className="text-center">Action</th>
                </tr>
              </thead>
              <tbody>
                {items.map((row) => {
                  const canWriteOff = Number(row.quantity_on_hand) > 0 && row.expiry_status !== "VALID";
                  return (
                    <tr key={row.batch_id}>
                      <td className="num" style={{ fontWeight: 600 }}>
                        {row.batch_number}
                      </td>
                      <td>
                        <div style={{ fontWeight: 600 }}>{row.product_name}</div>
                        <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                          {row.product_sku} · {row.category_name || "Uncategorized"}
                        </div>
                      </td>
                      <td className="num">{row.expiry_date || "No Expiry"}</td>
                      <td className="num">
                        {row.days_to_expiry === null
                          ? "—"
                          : row.days_to_expiry < 0
                            ? `${Math.abs(row.days_to_expiry)}d overdue`
                            : `${row.days_to_expiry}d`}
                      </td>
                      <td>
                        <span className={`badge ${EXPIRY_BADGES[row.expiry_status] || "badge-neutral"}`}>
                          {row.expiry_status.replace("_", " ")}
                        </span>
                      </td>
                      <td className="text-right num">
                        {formatQuantity(row.quantity_on_hand)} {row.base_uom}
                      </td>
                      <td className="text-right num">
                        {formatQuantity(row.quarantined_quantity)} {row.base_uom}
                      </td>
                      <td className="text-right num">₹{formatPrice(row.stock_value)}</td>
                      <td className="text-center">
                        {canWriteOff && onRequestWriteOff ? (
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() =>
                              onRequestWriteOff({
                                product_id: row.product_id,
                                adjustment_type: "ADJUSTMENT_OUT",
                                batch_id: row.batch_id,
                                entered_qty: String(row.quantity_on_hand),
                                entered_uom: row.base_uom,
                                reason:
                                  row.expiry_status === "EXPIRED"
                                    ? `Expired batch ${row.batch_number} disposal write-off`
                                    : `Near-expiry batch ${row.batch_number} adjustment`,
                              })
                            }
                          >
                            Write Off
                          </button>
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
          <div>Showing {items.length} of {total} batches</div>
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
    </div>
  );
}

