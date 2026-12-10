import { useCallback, useEffect, useState } from "react";
import { AlertCircle, Loader2, Search } from "lucide-react";
import { apiRequest } from "../../api/client";
import { formatPrice, formatQuantity } from "../../utils/formatters";

const MOVEMENT_LABELS = {
  OPENING_STOCK: "Opening Stock",
  GRN_RECEIPT: "Purchase (GRN)",
  SALE_ISSUE: "Sale Delivery",
  ADJUSTMENT_IN: "Adjustment (+)",
  ADJUSTMENT_OUT: "Adjustment (-)",
  RETURN_IN: "Sales Return (Restock)",
  RETURN_QUARANTINE: "Return (Quarantine)",
  RETURN_DAMAGED: "Return (Damaged)",
  RETURN_DISPOSED: "Return (Disposed)",
  RETURN_OUT: "Purchase Return",
};

export default function StockHistoryTab({ products }) {
  const [productId, setProductId] = useState("");
  const [movementType, setMovementType] = useState("");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [page, setPage] = useState(1);

  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const loadHistory = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await apiRequest("/api/inventory/movements", {
        params: {
          product_id: productId || undefined,
          movement_type: movementType || undefined,
          from_date: fromDate || undefined,
          to_date: toDate || undefined,
          search: appliedSearch || undefined,
          page,
          page_size: 25,
        },
      });
      setItems(res.items || []);
      setTotal(res.total || 0);
    } catch (err) {
      setError(err?.message || "Failed to load stock movement history.");
    } finally {
      setLoading(false);
    }
  }, [productId, movementType, fromDate, toDate, appliedSearch, page]);

  useEffect(() => {
    loadHistory();
  }, [loadHistory]);

  function handleReset() {
    setProductId("");
    setMovementType("");
    setFromDate("");
    setToDate("");
    setSearchInput("");
    setAppliedSearch("");
    setPage(1);
  }

  const totalPages = Math.max(1, Math.ceil(total / 25));

  return (
    <div style={{ display: "grid", gap: 14 }}>
      <div className="filter-bar">
        <div className="filter-search">
          <div className="input-icon-wrap">
            <Search size={15} className="input-icon-left" />
            <input
              type="search"
              className="input input-with-icon"
              placeholder="Search SKU, product, batch, or reference no..."
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
            />
          </div>
        </div>

        <select
          className="select filter-select"
          value={productId}
          onChange={(e) => {
            setProductId(e.target.value);
            setPage(1);
          }}
        >
          <option value="">All Products</option>
          {(products || []).map((p) => (
            <option key={p.id} value={p.id}>
              {p.name} ({p.sku})
            </option>
          ))}
        </select>

        <select
          className="select filter-select"
          value={movementType}
          onChange={(e) => {
            setMovementType(e.target.value);
            setPage(1);
          }}
        >
          <option value="">All Movement Types</option>
          {Object.entries(MOVEMENT_LABELS).map(([k, lbl]) => (
            <option key={k} value={k}>
              {lbl}
            </option>
          ))}
        </select>

        <div className="field" style={{ width: 145 }}>
          <label htmlFor="hist-from">From Date</label>
          <input
            id="hist-from"
            type="date"
            className="input"
            value={fromDate}
            onChange={(e) => {
              setFromDate(e.target.value);
              setPage(1);
            }}
          />
        </div>

        <div className="field" style={{ width: 145 }}>
          <label htmlFor="hist-to">To Date</label>
          <input
            id="hist-to"
            type="date"
            className="input"
            value={toDate}
            onChange={(e) => {
              setToDate(e.target.value);
              setPage(1);
            }}
          />
        </div>

        <button type="button" className="btn btn-secondary" onClick={handleReset}>
          Reset
        </button>
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => {
            setAppliedSearch(searchInput.trim());
            setPage(1);
          }}
        >
          Filter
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
                Loading immutable stock ledger...
              </span>
            </div>
          ) : items.length === 0 ? (
            <div className="empty-state">No stock movements recorded matching the current filters.</div>
          ) : (
            <table className="erp-table">
              <thead>
                <tr>
                  <th>Date &amp; Time</th>
                  <th>Product &amp; Batch</th>
                  <th>Type</th>
                  <th>Reference</th>
                  <th className="text-right">Prev Balance</th>
                  <th className="text-right">Qty Change</th>
                  <th className="text-right">Result Balance</th>
                  <th className="text-right">Unit Cost (₹)</th>
                  <th>Recorded By</th>
                </tr>
              </thead>
              <tbody>
                {items.map((row) => {
                  const deltaNum = Number(row.quantity_delta || 0);
                  const deltaSign = deltaNum > 0 ? "+" : "";
                  return (
                    <tr key={row.id}>
                      <td className="num" style={{ fontSize: "0.78rem" }}>
                        {new Date(row.created_at).toLocaleString()}
                      </td>
                      <td>
                        <div style={{ fontWeight: 600 }}>{row.product_name}</div>
                        <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                          {row.product_sku}
                          {row.batch_number ? ` · Batch ${row.batch_number}` : ""}
                        </div>
                      </td>
                      <td>
                        <span className="badge badge-neutral">
                          {MOVEMENT_LABELS[row.movement_type] || row.movement_type}
                        </span>
                      </td>
                      <td>
                        <div className="num" style={{ fontWeight: 500 }}>{row.reference_number}</div>
                        {row.notes && (
                          <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>{row.notes}</div>
                        )}
                      </td>
                      <td className="text-right num">
                        {formatQuantity(row.previous_balance)} {row.base_uom}
                      </td>
                      <td
                        className="text-right num"
                        style={{ fontWeight: 600, color: deltaNum >= 0 ? "#065F46" : "#B91C1C" }}
                      >
                        {deltaSign}
                        {formatQuantity(row.quantity_delta)} {row.base_uom}
                      </td>
                      <td className="text-right num" style={{ fontWeight: 600 }}>
                        {formatQuantity(row.resulting_balance)} {row.base_uom}
                      </td>
                      <td className="text-right num">₹{formatPrice(row.unit_cost)}</td>
                      <td>{row.created_by_name}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>

        <div className="table-footer">
          <div>Showing {items.length} of {total} ledger entries</div>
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

