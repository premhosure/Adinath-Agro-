import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { AlertCircle, Loader2, Search, ShoppingCart } from "lucide-react";
import { apiRequest } from "../../api/client";
import { formatPrice, formatQuantity } from "../../utils/formatters";

export default function LowStockTab({ categories }) {
  const navigate = useNavigate();
  const [searchInput, setSearchInput] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [categoryId, setCategoryId] = useState("");
  const [includeOos, setIncludeOos] = useState(true);
  const [page, setPage] = useState(1);

  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const loadLowStock = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await apiRequest("/api/inventory/low-stock", {
        params: {
          search: appliedSearch || undefined,
          category_id: categoryId || undefined,
          include_out_of_stock: includeOos,
          page,
          page_size: 20,
        },
      });
      setItems(res.items || []);
      setTotal(res.total || 0);
    } catch (err) {
      setError(err?.message || "Failed to load low-stock products.");
    } finally {
      setLoading(false);
    }
  }, [appliedSearch, categoryId, includeOos, page]);

  useEffect(() => {
    loadLowStock();
  }, [loadLowStock]);

  const totalPages = Math.max(1, Math.ceil(total / 20));

  return (
    <div style={{ display: "grid", gap: 14 }}>
      <div className="filter-bar">
        <div className="filter-search">
          <div className="input-icon-wrap">
            <Search size={15} className="input-icon-left" />
            <input
              type="search"
              className="input input-with-icon"
              placeholder="Search low-stock products by name, SKU, or category..."
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
            />
          </div>
        </div>

        <select
          className="select filter-select"
          value={categoryId}
          onChange={(e) => {
            setCategoryId(e.target.value);
            setPage(1);
          }}
        >
          <option value="">All Categories</option>
          {(categories || []).map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>

        <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: "0.82rem", cursor: "pointer" }}>
          <input
            type="checkbox"
            checked={includeOos}
            onChange={(e) => {
              setIncludeOos(e.target.checked);
              setPage(1);
            }}
          />
          Include Out-of-Stock Items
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
                Checking minimum stock thresholds...
              </span>
            </div>
          ) : items.length === 0 ? (
            <div className="empty-state">All active products meet their configured stock thresholds.</div>
          ) : (
            <table className="erp-table">
              <thead>
                <tr>
                  <th>SKU</th>
                  <th>Product &amp; Category</th>
                  <th className="text-right">On Hand</th>
                  <th className="text-right">Available</th>
                  <th className="text-right">Min Stock</th>
                  <th className="text-right">Shortage</th>
                  <th>Preferred Supplier</th>
                  <th className="text-right">Suggested Order</th>
                  <th className="text-center">Action</th>
                </tr>
              </thead>
              <tbody>
                {items.map((row) => (
                  <tr key={row.product_id}>
                    <td className="num" style={{ fontWeight: 600 }}>
                      {row.sku}
                    </td>
                    <td>
                      <div style={{ fontWeight: 600 }}>{row.name}</div>
                      <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                        {row.category_name || "Uncategorized"} ·{" "}
                        <span className={`badge ${row.stock_status === "out_of_stock" ? "badge-danger" : "badge-warn"}`}>
                          {row.stock_status === "out_of_stock" ? "Out of Stock" : "Low Stock"}
                        </span>
                      </div>
                    </td>
                    <td className="text-right num">
                      {formatQuantity(row.quantity_on_hand)} {row.base_uom}
                    </td>
                    <td className="text-right num">
                      {formatQuantity(row.available_quantity)} {row.base_uom}
                    </td>
                    <td className="text-right num">
                      {formatQuantity(row.min_stock_level)} {row.base_uom}
                    </td>
                    <td className="text-right num" style={{ color: "#B91C1C", fontWeight: 600 }}>
                      {formatQuantity(row.shortage_qty)}
                    </td>
                    <td>{row.preferred_supplier_name || "—"}</td>
                    <td className="text-right num">
                      <div>
                        <strong>{formatQuantity(row.suggested_order_qty)}</strong> {row.base_uom}
                      </div>
                      <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
                        Est ₹{formatPrice(Number(row.suggested_order_qty) * Number(row.default_purchase_price || 0))}
                      </div>
                    </td>
                    <td className="text-center">
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        onClick={() =>
                          navigate(
                            `/purchase?newPoProduct=${encodeURIComponent(row.product_id)}&suggestedQty=${encodeURIComponent(row.suggested_order_qty)}${
                              row.preferred_supplier_id ? `&supplierId=${encodeURIComponent(row.preferred_supplier_id)}` : ""
                            }`
                          )
                        }
                      >
                        <ShoppingCart size={13} />
                        Create PO
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        <div className="table-footer">
          <div>Showing {items.length} of {total} alert items</div>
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

