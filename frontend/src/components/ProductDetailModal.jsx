import { useEffect, useState } from "react";
import { Loader2, X } from "lucide-react";
import { apiRequest } from "../api/client";
import { formatPrice, formatQuantity } from "../utils/formatters";

export default function ProductDetailModal({
  product,
  onClose,
  onEdit,
  onToggleStatus,
  togglingStatus = false,
}) {
  const [tab, setTab] = useState("overview");
  const [batches, setBatches] = useState([]);
  const [movements, setMovements] = useState([]);
  const [priceHistory, setPriceHistory] = useState({ selling_history: [], supplier_history: [] });
  const [loadingExtra, setLoadingExtra] = useState(false);

  useEffect(() => {
    if (!product) return;
    setTab("overview");
    let cancelled = false;
    setLoadingExtra(true);
    Promise.all([
      apiRequest(`/api/inventory/products/${product.id}/batches`),
      apiRequest(`/api/inventory/products/${product.id}/movements`),
      apiRequest(`/api/inventory/products/${product.id}/price-history`),
    ])
      .then(([b, m, h]) => {
        if (!cancelled) {
          setBatches(b || []);
          setMovements(m || []);
          setPriceHistory(h || { selling_history: [], supplier_history: [] });
        }
      })
      .catch(() => {
        // Detail view handles overview even if extra tabs fail cleanly
      })
      .finally(() => {
        if (!cancelled) setLoadingExtra(false);
      });
    return () => {
      cancelled = true;
    };
  }, [product]);

  if (!product) return null;

  const isGoods = product.item_type !== "service";

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 760 }}>
        <div className="modal-header">
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <h3>{product.name}</h3>
            <span className={`badge ${product.is_active ? "badge-success" : "badge-neutral"}`}>
              {product.is_active ? "Active" : "Inactive"}
            </span>
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={onClose}
            aria-label="Close details modal"
          >
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          <div className="tab-strip">
            <button
              type="button"
              className={`tab-btn${tab === "overview" ? " active" : ""}`}
              onClick={() => setTab("overview")}
            >
              Overview
            </button>
            <button
              type="button"
              className={`tab-btn${tab === "batches" ? " active" : ""}`}
              onClick={() => setTab("batches")}
            >
              Batches ({batches.length})
            </button>
            <button
              type="button"
              className={`tab-btn${tab === "movements" ? " active" : ""}`}
              onClick={() => setTab("movements")}
            >
              Stock Ledger ({movements.length})
            </button>
            <button
              type="button"
              className={`tab-btn${tab === "history" ? " active" : ""}`}
              onClick={() => setTab("history")}
            >
              Price History ({priceHistory.selling_history.length + priceHistory.supplier_history.length})
            </button>
          </div>

          {tab === "overview" && (
            <>
              {product.description && (
                <div
                  style={{
                    fontSize: "0.86rem",
                    color: "var(--text-secondary)",
                    background: "var(--bg-subtle)",
                    border: "1px solid var(--border-subtle)",
                    borderRadius: "var(--radius-sm)",
                    padding: "8px 12px",
                  }}
                >
                  {product.description}
                </div>
              )}

              <div className="detail-grid">
                <div className="detail-item">
                  <div className="detail-label">SKU</div>
                  <div className="detail-value num">{product.sku}</div>
                </div>

                <div className="detail-item">
                  <div className="detail-label">Category</div>
                  <div className="detail-value">{product.category_name || "Uncategorized"}</div>
                </div>

                <div className="detail-item">
                  <div className="detail-label">Barcode</div>
                  <div className="detail-value num">{product.barcode || "—"}</div>
                </div>

                <div className="detail-item">
                  <div className="detail-label">Base Inventory Unit</div>
                  <div className="detail-value">{product.base_uom}</div>
                </div>

                <div className="detail-item">
                  <div className="detail-label">Purchase Unit Conversion</div>
                  <div className="detail-value num">
                    {product.purchase_uom
                      ? `1 ${product.purchase_uom} = ${formatQuantity(product.purchase_uom_factor)} ${product.base_uom}`
                      : `Uses base unit (${product.base_uom})`}{" "}
                    (Default: {product.default_purchase_uom || product.base_uom})
                  </div>
                </div>

                <div className="detail-item">
                  <div className="detail-label">Sales Unit Conversion</div>
                  <div className="detail-value num">
                    {product.sales_uom
                      ? `1 ${product.sales_uom} = ${formatQuantity(product.sales_uom_factor)} ${product.base_uom}`
                      : `Uses base unit (${product.base_uom})`}{" "}
                    (Default: {product.default_sales_uom || product.base_uom})
                  </div>
                </div>

                <div className="detail-item">
                  <div className="detail-label">Current Stock</div>
                  <div className="detail-value num">
                    {isGoods
                      ? `${formatQuantity(product.quantity_on_hand)} ${product.base_uom}`
                      : "Service item"}
                  </div>
                </div>

                <div className="detail-item">
                  <div className="detail-label">WAC &amp; Stock Value</div>
                  <div className="detail-value num">
                    {isGoods
                      ? `WAC ₹${formatPrice(product.weighted_avg_cost)} | Total ₹${formatPrice(product.total_inventory_value)}`
                      : "—"}
                  </div>
                </div>

                <div className="detail-item">
                  <div className="detail-label">Default Purchase Price</div>
                  <div className="detail-value num">
                    ₹{formatPrice(product.default_purchase_price)}
                  </div>
                </div>

                <div className="detail-item">
                  <div className="detail-label">Selling Price</div>
                  <div className="detail-value num">
                    ₹{formatPrice(product.default_sale_price)}
                  </div>
                </div>

                <div className="detail-item">
                  <div className="detail-label">Min / Max Stock</div>
                  <div className="detail-value num">
                    {formatQuantity(product.min_stock_level)} /{" "}
                    {product.max_stock_level !== null && product.max_stock_level !== undefined
                      ? formatQuantity(product.max_stock_level)
                      : "No limit"}{" "}
                    {product.base_uom}
                  </div>
                </div>

                <div className="detail-item">
                  <div className="detail-label">GST &amp; Tax Mode</div>
                  <div className="detail-value">
                    {Number(product.gst_rate ?? 0).toFixed(2)}% GST (
                    {product.is_tax_inclusive ? "Tax Inclusive" : "Tax Exclusive"})
                  </div>
                </div>

                <div className="detail-item">
                  <div className="detail-label">Batch Tracking</div>
                  <div className="detail-value">
                    {product.track_batch ? "Enabled" : "Disabled"}
                  </div>
                </div>

                <div className="detail-item">
                  <div className="detail-label">Expiry Tracking</div>
                  <div className="detail-value">
                    {product.track_expiry ? "Enabled (requires batch tracking)" : "Disabled"}
                  </div>
                </div>
              </div>
            </>
          )}

          {tab === "batches" && (
            <div className="table-wrap">
              {loadingExtra ? (
                <div className="empty-state">
                  <Loader2 size={16} className="spin" /> Loading batches...
                </div>
              ) : batches.length === 0 ? (
                <div className="empty-state">No batch balances recorded yet.</div>
              ) : (
                <table className="erp-table">
                  <thead>
                    <tr>
                      <th>Batch No.</th>
                      <th>Mfg Date</th>
                      <th>Expiry Date</th>
                      <th className="text-right">Qty ({product.base_uom})</th>
                      <th className="text-right">WAC (₹)</th>
                      <th className="text-right">Value (₹)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {batches.map((b) => (
                      <tr key={b.id}>
                        <td className="num" style={{ fontWeight: 600 }}>{b.batch_number}</td>
                        <td>{b.manufacture_date || "—"}</td>
                        <td>{b.expiry_date || "—"}</td>
                        <td className="text-right num">{formatQuantity(b.quantity_on_hand)}</td>
                        <td className="text-right num">{formatPrice(b.weighted_avg_cost)}</td>
                        <td className="text-right num">{formatPrice(b.total_inventory_value)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}

          {tab === "movements" && (
            <div className="table-wrap">
              {loadingExtra ? (
                <div className="empty-state">
                  <Loader2 size={16} className="spin" /> Loading stock movements...
                </div>
              ) : movements.length === 0 ? (
                <div className="empty-state">No stock movements posted yet.</div>
              ) : (
                <table className="erp-table">
                  <thead>
                    <tr>
                      <th>Ref</th>
                      <th>Type</th>
                      <th>Entered</th>
                      <th className="text-right">Base Delta</th>
                      <th className="text-right">Unit Cost (₹)</th>
                      <th className="text-right">Balance After</th>
                      <th className="text-right">WAC After (₹)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {movements.map((m) => (
                      <tr key={m.id}>
                        <td className="num" style={{ fontWeight: 600 }}>{m.reference_number}</td>
                        <td>{m.movement_type}</td>
                        <td className="num">
                          {formatQuantity(m.entered_qty)} {m.entered_uom}
                        </td>
                        <td className="text-right num">{formatQuantity(m.quantity_delta)}</td>
                        <td className="text-right num">{formatPrice(m.unit_cost)}</td>
                        <td className="text-right num">{formatQuantity(m.balance_qty_after)}</td>
                        <td className="text-right num">{formatPrice(m.wac_after)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}

          {tab === "history" && (
            <div style={{ display: "grid", gap: 14 }}>
              <div>
                <h4 style={{ margin: "0 0 8px", fontSize: "0.88rem" }}>Selling Price History</h4>
                {priceHistory.selling_history.length === 0 ? (
                  <div className="empty-state" style={{ padding: 14 }}>
                    No selling price changes recorded yet.
                  </div>
                ) : (
                  <table className="erp-table">
                    <thead>
                      <tr>
                        <th>Date</th>
                        <th className="text-right">Old Price (₹)</th>
                        <th className="text-right">New Price (₹)</th>
                        <th>Reason</th>
                      </tr>
                    </thead>
                    <tbody>
                      {priceHistory.selling_history.map((h) => (
                        <tr key={h.id}>
                          <td>{h.created_at.slice(0, 10)}</td>
                          <td className="text-right num">{formatPrice(h.old_selling_price)}</td>
                          <td className="text-right num">{formatPrice(h.new_selling_price)}</td>
                          <td>{h.reason || "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>

              <div>
                <h4 style={{ margin: "0 0 8px", fontSize: "0.88rem" }}>Supplier Purchase Price History</h4>
                {priceHistory.supplier_history.length === 0 ? (
                  <div className="empty-state" style={{ padding: 14 }}>
                    No supplier price records yet.
                  </div>
                ) : (
                  <table className="erp-table">
                    <thead>
                      <tr>
                        <th>Date</th>
                        <th>Supplier</th>
                        <th>Source</th>
                        <th>Unit</th>
                        <th className="text-right">Rate (₹)</th>
                      </tr>
                    </thead>
                    <tbody>
                      {priceHistory.supplier_history.map((h) => (
                        <tr key={h.id}>
                          <td>{h.created_at.slice(0, 10)}</td>
                          <td>{h.supplier_name}</td>
                          <td>{h.source_type}</td>
                          <td>{h.uom_name}</td>
                          <td className="text-right num">{formatPrice(h.purchase_price)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </div>
          )}
        </div>

        <div className="modal-footer">
          <button
            type="button"
            className="btn btn-secondary"
            disabled={togglingStatus}
            onClick={() => onToggleStatus(product)}
          >
            {togglingStatus
              ? "Updating..."
              : product.is_active
                ? "Deactivate Product"
                : "Activate Product"}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => {
              onClose();
              onEdit(product);
            }}
          >
            Edit Product
          </button>
        </div>
      </div>
    </div>
  );
}
